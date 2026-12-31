// What the right column of the Overview says of each workload.
import type { Workload } from '../api/types';
import { type Run, sameId, slotWaiters } from '../timeline/runs';
import { duration, time } from '../ui/format';
import { type Failure, settled, TOLD_S } from './headline';
import { isOpen, neverRan } from './jobs';
import { awaited } from './waiting';

export interface DeploymentLine {
    desired: number;
    ready: number;
    chip: string;
    detail: string;
    state: string;
    tone: 'good' | 'bad' | 'moving' | 'plain';
}

export interface JobLine {
    mark: 'done' | 'failed' | 'running' | 'waiting' | 'stopped' | 'idle';
    chip?: string;
    detail?: string;
    state: string;
    tone: 'bad' | 'plain';
    /** What a running Job reported, from 0 to 100. */
    progress?: number;
}

/** The revision that runs, or those: `Revisions 4 and 5`. */
export function revisions(workload: Workload): string {
    const running = workload.instance_revisions
        .filter(item => item.instances > 0)
        .map(item => item.revision)
        .sort((a, b) => a - b);
    if (running.length < 2) return `Revision ${running[0] ?? workload.template_revision}`;
    return `Revisions ${running.slice(0, -1).join(', ')} and ${running.at(-1)}`;
}

/** A reason may have more lines: it is told on one. */
export const oneLine = (reason: string) => reason.replace(/\s+/g, ' ');

/** `failure` is the one of the workload that is open. */
export function deploymentRow(workload: Workload, failure?: Failure): DeploymentLine {
    const desired = workload.desired_replicas ?? 0;
    const { ready } = workload;
    const waiting = slotWaiters(workload);
    const needed = awaited(workload);
    const line = { desired, ready, chip: `×${desired}`, detail: revisions(workload) };
    if (desired === 0) return { ...line, state: 'Stopped', tone: 'plain' };
    // Before what the replicas are now: between two failures they are all ready.
    if (failure?.failing) {
        const detail = failure.reason ? oneLine(failure.reason) : line.detail;
        return { ...line, detail, state: 'Failing', tone: 'bad' };
    }
    if (settled(workload)) return { ...line, state: 'Ready', tone: 'good' };
    return {
        ...line,
        detail: needed ? `Waiting for ${needed}`
            : waiting > 0 ? `${waiting} waiting for a slot` : line.detail,
        state: `${ready} of ${desired}`,
        tone: failure ? 'bad' : 'moving',
    };
}

/** The last attempt of the Job: the one still going, else the last to end. */
function lastRun(workload: Workload, runs: Run[]): Run | undefined {
    const own = runs.filter(run => sameId(run.workload, workload.name)
        && (run.workloadId === null || sameId(run.workloadId, workload.workload_id)));
    const at = (run: Run) => run.to ?? Infinity;
    return own.sort((a, b) => at(a) - at(b)).at(-1);
}

/** A Job that has not ended: it runs, or it waits for something. */
function unfinished(workload: Workload, run: Run | undefined, now: number): JobLine {
    const needed = awaited(workload);
    const waiting = needed ? `Waiting for ${needed}`
        : slotWaiters(workload) > 0 ? 'Waiting for a slot'
        : workload.next_retry_delay !== null ? 'Next attempt soon' : null;
    if (waiting) return { mark: 'waiting', detail: waiting, state: 'Waiting', tone: 'plain' };
    const line: JobLine = { mark: 'running', state: 'Running', tone: 'plain' };
    if (workload.progress !== null) line.progress = workload.progress;
    if (!run || run.to !== null || run.from === null) return line;
    return { ...line, chip: time(run.from, now), detail: duration(now - run.from) };
}

/** How an ended Job is told, by its result. */
export const ENDS = {
    succeeded: { mark: 'done', state: 'Done', tone: 'plain' },
    failed: { mark: 'failed', state: 'Failed', tone: 'bad' },
    cancelled: { mark: 'stopped', state: 'Stopped', tone: 'plain' },
    unconfirmed: { mark: 'stopped', state: 'Unconfirmed', tone: 'plain' },
} as const;

export function jobRow(workload: Workload, runs: Run[], now: number): JobLine {
    if (neverRan(workload)) return { mark: 'idle', state: 'Never run', tone: 'plain' };
    const run = lastRun(workload, runs);
    const { result } = workload;
    if (result === null) return unfinished(workload, run, now);
    const line: JobLine = { ...ENDS[result] };
    const to = run?.to ?? null;
    if (to !== null) line.chip = time(to, now);
    if (result === 'failed') {
        const reason = workload.reason ?? run?.reason;
        if (reason) line.detail = oneLine(reason);
    }
    if (result === 'succeeded' && to !== null && run!.from !== null) {
        line.detail = duration(to - run!.from);
    }
    return line;
}

// Ended Jobs shown before the rest is folded.
const SHOWN_ENDED = 5;

/**
 * The Jobs as listed: those that go on, those that never ran, then the ended ones,
 * newest first.
 * A Job ended when its run in the history did, else when the console saw it end
 * (`seen`, by workload_id); one with neither time goes last. Beyond five the ended
 * ones are folded, but never a failure of the last hour or of unknown time.
 */
export function orderJobs(
    jobs: Workload[], runs: Run[], seen: Record<string, number>, now: number,
) {
    const ended = jobs.filter(job => job.result !== null)
        .map(job => ({ job, end: lastRun(job, runs)?.to ?? seen[job.workload_id] ?? null }))
        .sort((a, b) => (b.end ?? 0) - (a.end ?? 0));
    const kept = ({ job, end }: (typeof ended)[number]) =>
        job.result === 'failed' && (end === null || now - end < TOLD_S);
    const listed = ended.filter((item, i) => i < SHOWN_ENDED || kept(item));
    const names = new Set(listed.map(item => item.job));
    return {
        shown: [...jobs.filter(isOpen), ...jobs.filter(neverRan), ...listed.map(item => item.job)],
        older: ended.filter(item => !names.has(item.job)).map(item => item.job),
    };
}
