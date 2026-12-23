// The one line under the title: an open failure, else what is going on, else
// that all is well.
import type { Workload } from '../api/types';
import { arrange, type Row, type Run, sameId } from '../timeline/runs';
import { time } from '../ui/format';

// Seconds a failure stays open, and a retry must last to close it.
const OPEN_S = 300;
// Seconds a failed Job is told by name.
const JOB_S = 3600;

export interface Note {
    note: string;
    tone?: 'good' | 'bad';
}

const failedIn = (row: Row, workload: Workload) => row.runs.map((run, i) => ({
    run, next: row.runs[i + 1],
})).filter(({ run }) => run.outcome === 'failed'
    && (run.workloadId === null || sameId(run.workloadId, workload.workload_id)));

function stillOpen(run: Run, next: Run | undefined, workload: Workload, now: number) {
    if (now - run.to! < OPEN_S) return true;
    if (workload.available >= (workload.desired_replicas ?? 0)) return false;
    return !next || (next.to ?? now) - next.from! < OPEN_S;
}

/** When the failure to tell of the workload happened, null if there is none. */
function failedAt(workload: Workload, rows: Row[], now: number): number | null {
    const failures = rows.flatMap(row => failedIn(row, workload));
    if (workload.workload_type === 'job') {
        if (workload.result !== 'failed') return null;
        const last = Math.max(...failures.map(({ run }) => run.to!));
        return now - last < JOB_S ? last : null;
    }
    const open = failures
        .filter(({ run, next }) => stillOpen(run, next, workload, now))
        .map(({ run }) => run.to!);
    return open.length ? Math.max(...open) : null;
}

function openFailure(workloads: Workload[], runs: Run[], now: number): Note | null {
    const rows = new Map(arrange(runs, workloads).map(group => [group.name, group.rows]));
    let latest: { name: string; at: number } | null = null;
    for (const workload of workloads) {
        const at = failedAt(workload, rows.get(workload.name) ?? [], now);
        if (at !== null && (!latest || at > latest.at)) latest = { name: workload.name, at };
    }
    return latest && { note: `${latest.name} failed at ${time(latest.at, now)}`, tone: 'bad' };
}

/** Whether every replica asked for is in place and nothing else is going on. */
function settled(workload: Workload): boolean {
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
    if (missing > 0) return `${name} is starting ${replicas(missing)}`;
    return stopping > 0 ? `${name} is stopping ${replicas(stopping)}` : null;
}

export function headline(
    { workloads, runs, now }: { workloads: Workload[]; runs: Run[]; now: number },
): Note {
    if (!workloads.length) return { note: 'No workloads yet' };
    const failure = openFailure(workloads, runs, now);
    if (failure) return failure;
    for (const workload of workloads) {
        const note = change(workload);
        if (note) return { note };
    }
    const failed = workloads.filter(item =>
        item.workload_type === 'job' && item.result === 'failed').length;
    if (failed) return { note: `${failed} ${failed === 1 ? 'job' : 'jobs'} failed` };
    return { note: 'All workloads are fine', tone: 'good' };
}
