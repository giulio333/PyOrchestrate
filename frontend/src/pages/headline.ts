// The one line under the title: an open failure, else what is going on, else
// that all is well.
import type { Workload } from '../api/types';
import { type Group, type Row, type Run, sameId, slotWaiters } from '../timeline/runs';
import { time } from '../ui/format';
import { awaited, onTheirWay } from './waiting';

// Seconds a failure stays open, and a retry must last to close it.
const OPEN_S = 300;
// Seconds beyond which no failure is told by name, a failed Job's included.
export const TOLD_S = 3600;

export interface Note {
    note: string;
    tone?: 'good' | 'bad';
}

const ofWorkload = (run: Run, workload: Workload) =>
    run.workloadId === null || sameId(run.workloadId, workload.workload_id);

const failedIn = (row: Row, workload: Workload) => row.runs.map((run, i) => ({
    run, next: row.runs[i + 1],
})).filter(({ run }) => run.outcome === 'failed' && ofWorkload(run, workload));

/** A retry that has ended is judged by its own outcome, not here. */
function stillOpen(run: Run, next: Run | undefined, workload: Workload, now: number) {
    const age = now - run.to!;
    if (age < OPEN_S) return true;
    if (age >= TOLD_S || workload.available >= (workload.desired_replicas ?? 0)) return false;
    return !next || (next.to === null && now - next.from! < OPEN_S);
}

/** A failed Job is told by the end of its last attempt, however that one ended. */
function jobFailedAt(workload: Workload, rows: Row[], now: number): number | null {
    if (workload.result !== 'failed') return null;
    const ends = rows.flatMap(row => row.runs)
        .filter(run => run.to !== null && ofWorkload(run, workload))
        .map(run => run.to!);
    const last = Math.max(...ends);
    return now - last < TOLD_S ? last : null;
}

/** When the failure to tell of the workload happened, null if there is none. */
function failedAt(workload: Workload, rows: Row[], now: number): number | null {
    if (workload.workload_type === 'job') return jobFailedAt(workload, rows, now);
    const open = rows.flatMap(row => failedIn(row, workload))
        .filter(({ run, next }) => stillOpen(run, next, workload, now))
        .map(({ run }) => run.to!);
    return open.length ? Math.max(...open) : null;
}

export type Failure = { name: string; at: number } | null;

/** The workload whose failure is the one to tell, from all the runs in rows. */
export function openFailure(workloads: Workload[], groups: Group[], now: number): Failure {
    const rows = new Map(groups.map(group => [group.name, group.rows]));
    let latest: Failure = null;
    for (const workload of workloads) {
        const at = failedAt(workload, rows.get(workload.name) ?? [], now);
        if (at !== null && (!latest || at > latest.at)) latest = { name: workload.name, at };
    }
    return latest;
}

/** Whether every replica asked for is in place and nothing else is going on. */
export function settled(workload: Workload): boolean {
    const { desired_replicas, ready, available, active, queued, starting, stopping } = workload;
    return [ready, available, active].every(count => count === desired_replicas)
        && queued + starting + stopping === 0;
}

/** What a Deployment is still doing, null once it has settled. */
function change(workload: Workload): string | null {
    const { name, template_revision, ready, stopping } = workload;
    if (workload.workload_type !== 'deployment') return null;
    const replicas = (count: number) => `${count} ${count === 1 ? 'replica' : 'replicas'}`;
    // Settled, older replicas are only pinned: no rollout has been asked for.
    const behind = workload.instance_revisions.some(item => item.revision < template_revision);
    if (behind && !settled(workload)) {
        return `${name} is moving to revision ${template_revision}`;
    }
    const missing = (workload.desired_replicas ?? 0) - ready;
    const needed = awaited(workload);
    if (needed && missing > 0 && !onTheirWay(workload)) return `${name} is waiting for ${needed}`;
    const waiting = Math.min(slotWaiters(workload), Math.max(0, missing));
    if (missing > waiting) return `${name} is starting ${replicas(missing - waiting)}`;
    if (waiting > 0) {
        const are = waiting === 1 ? 'is' : 'are';
        return `${replicas(waiting)} of ${name} ${are} waiting for a slot`;
    }
    return stopping > 0 ? `${name} is stopping ${replicas(stopping)}` : null;
}

export function headline(
    { workloads, failure, now }: { workloads: Workload[]; failure: Failure; now: number },
): Note {
    if (!workloads.length) return { note: 'No workloads yet' };
    if (failure) {
        return { note: `${failure.name} failed at ${time(failure.at, now)}`, tone: 'bad' };
    }
    for (const workload of workloads) {
        const note = change(workload);
        if (note) return { note };
    }
    const failed = workloads.filter(item =>
        item.workload_type === 'job' && item.result === 'failed').length;
    if (failed) return { note: `${failed} ${failed === 1 ? 'job' : 'jobs'} failed` };
    return { note: 'All workloads are fine', tone: 'good' };
}
