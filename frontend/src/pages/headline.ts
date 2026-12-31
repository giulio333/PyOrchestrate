// The one line under the title: the open failures, else what is going on, else
// that all is well.
import type { Workload } from '../api/types';
import { type Group, retries, type Row, type Run, sameId, slotWaiters } from '../timeline/runs';
import { time } from '../ui/format';
import { awaited, onTheirWay } from './waiting';

// Seconds a failure stays open, and a retry must last to close it.
export const OPEN_S = 300;
// Seconds beyond which no failure is told by name, a failed Job's included.
export const TOLD_S = 3600;

export interface Note {
    note: string;
    tone?: 'good' | 'bad';
}

const ofWorkload = (run: Run, workload: Workload) =>
    run.workloadId === null || sameId(run.workloadId, workload.workload_id);

const failedIn = (row: Row, workload: Workload) => row.runs.map((run, i) => ({
    run, before: row.runs[i - 1], next: row.runs[i + 1],
})).filter(({ run }) => run.outcome === 'failed' && ofWorkload(run, workload));

type Failed = ReturnType<typeof failedIn>[number];

/** The run before it failed too, and not long ago: the replica recovers only to fail. */
const repeats = ({ run, before }: Failed, workload: Workload) =>
    before?.outcome === 'failed' && ofWorkload(before, workload)
    && run.to! - before.to! < TOLD_S;

const isShort = (workload: Workload) =>
    workload.available < (workload.desired_replicas ?? 0);

/** A retry that has ended is judged by its own outcome, not here. */
function stillOpen(failed: Failed, workload: Workload, now: number) {
    const { run, next } = failed;
    const age = now - run.to!;
    if (age < OPEN_S) return true;
    // The pause before a retry may be longer than that: a retry that is up proves
    // nothing yet if the one before it failed too.
    if (age >= TOLD_S || !(isShort(workload) || (next && repeats(failed, workload)))) return false;
    return !next || (next.to === null && now - next.from! < OPEN_S);
}

/** The end of the last attempt of a failed Job, however that one ended. */
function jobFailure(workload: Workload, rows: Row[], now: number): Failure | null {
    if (workload.result !== 'failed') return null;
    const ends = rows.flatMap(row => row.runs)
        .filter(run => run.to !== null && ofWorkload(run, workload))
        .map(run => run.to!);
    const at = Math.max(...ends);
    if (now - at >= TOLD_S) return null;
    return {
        name: workload.name, at, reason: workload.reason, count: 1, since: at, failing: true,
    };
}

/**
 * The failures one after the other up to the last open one of the row, oldest first. A run
 * that lasted enough to close a failure starts a new series.
 */
function seriesOf(row: Row, open: Failed[]): Run[] {
    let at = row.runs.findLastIndex(run => open.some(failed => failed.run === run));
    if (at < 0) return [];
    const series = [row.runs[at]!];
    for (; at > 0; at -= 1) {
        const [before, run] = [row.runs[at - 1]!, row.runs[at]!];
        const held = run.from === null || run.to! - run.from >= OPEN_S;
        // Another workload may have had the row before.
        if (held || before.outcome !== 'failed' || !retries(before, run)) break;
        series.unshift(before);
    }
    return series;
}

/** The latest failure of the Deployment that is open. */
function deploymentFailure(workload: Workload, rows: Row[], now: number): Failure | null {
    const open = rows.flatMap(row => failedIn(row, workload))
        .filter(failed => stillOpen(failed, workload, now))
        .sort((a, b) => a.run.to! - b.run.to!);
    const last = open.at(-1);
    if (!last) return null;
    const series = rows.flatMap(row => seriesOf(row, open));
    return {
        name: workload.name, at: last.run.to!, reason: last.run.reason,
        count: series.length, since: Math.min(...series.map(run => run.to!)),
        failing: open.some(failed =>
            repeats(failed, workload) || (!failed.next && isShort(workload))),
    };
}

/** A failure that is open: nothing has made up for it yet. */
export interface Failure {
    name: string;
    at: number;
    reason: string | null;
    /** How many failures there were in a row, of all the replicas, and when the first was. */
    count: number;
    since: number;
    /** It goes on failing, or nothing runs in its place: not one it recovered from. */
    failing: boolean;
}

/** The failures to tell, one for each workload and in their order, from all the runs in rows. */
export function openFailures(workloads: Workload[], groups: Group[], now: number): Failure[] {
    const rows = new Map(groups.map(group => [group.name, group.rows]));
    return workloads.flatMap(workload => {
        const failure = workload.workload_type === 'job' ? jobFailure : deploymentFailure;
        return failure(workload, rows.get(workload.name) ?? [], now) ?? [];
    });
}

// Workloads named in the line under the title.
const NAMED = 3;

/** That line in parts, as the names are links on the Overview; null without a failure. */
export function attention(failures: Failure[], now: number) {
    if (!failures.length) return null;
    const names = failures.slice(0, NAMED).map(({ name }) => name);
    if (failures.length === 1) {
        return { before: '', names, after: ` failed at ${time(failures[0]!.at, now)}` };
    }
    const others = failures.length - names.length;
    return {
        before: `${failures.length} workloads need attention: `, names,
        after: others > 0 ? ` and ${others} more` : '',
    };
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
    { workloads, failures, now }: { workloads: Workload[]; failures: Failure[]; now: number },
): Note {
    if (!workloads.length) return { note: 'No workloads yet' };
    const told = attention(failures, now);
    if (told) return { note: told.before + told.names.join(', ') + told.after, tone: 'bad' };
    for (const workload of workloads) {
        const note = change(workload);
        if (note) return { note };
    }
    const failed = workloads.filter(item =>
        item.workload_type === 'job' && item.result === 'failed').length;
    if (failed) return { note: `${failed} ${failed === 1 ? 'job' : 'jobs'} failed` };
    return { note: 'All workloads are fine', tone: 'good' };
}
