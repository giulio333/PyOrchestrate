// What the page of a workload says of it.
import { ApiError } from '../api/client';
import type { Workload } from '../api/types';
import { type Group, type Row, type Run, sameId, slotWaiters } from '../timeline/runs';
import { time } from '../ui/format';
import { type Failure, headline, type Note, openFailures, settled } from './headline';
import { isOpen, neverRan } from './jobs';
import { jobRow, oneLine, revisions } from './lines';
import { awaited, onTheirWay, whyWaiting } from './waiting';

const plural = (count: number) => `${count} ${count === 1 ? 'replica' : 'replicas'}`;

/** A replica of a rollout starts before the older one ends, or so many seconds after. */
export const GIVE_WAY_S = 60;

/**
 * When the last replica of an older revision gave way: the start of the newest run
 * of this revision that began before, or soon after, the end of the last older one.
 * A replica that a later scale added is none of the rollout.
 */
function rolledOutAt(rows: Row[], workload: Workload): number | null {
    const revision = workload.template_revision;
    const runs = rows.flatMap(row => row.runs).filter(run =>
        run.workloadId === null || sameId(run.workloadId, workload.workload_id));
    const older = runs.filter(run => run.revision !== null && run.revision < revision);
    if (!older.length || older.some(run => run.to === null)) return null;
    const until = Math.max(...older.map(run => run.to!)) + GIVE_WAY_S;
    const starts = runs.flatMap(run => (
        run.revision === revision && run.from !== null && run.from <= until ? [run.from] : []));
    return starts.length ? Math.max(...starts) : null;
}

/** The revision that runs, and when the last replica got to it. */
function revisionNote(rows: Row[], workload: Workload, now: number): Note {
    const behind = workload.instance_revisions.some(item =>
        item.instances > 0 && item.revision !== workload.template_revision);
    // Older replicas are pinned: nothing has been rolled out to them.
    if (behind) return { note: revisions(workload) };
    const revision = `Revision ${workload.template_revision}`;
    const at = workload.template_revision > 1 && settled(workload)
        ? rolledOutAt(rows, workload) : null;
    if (at === null) return { note: revision };
    return { note: `${revision}, rolled out at ${time(at, now)}`, tone: 'good' };
}

/** Asked for none, and none is left. */
export const noReplicas = (workload: Workload) =>
    workload.desired_replicas === 0 && workload.active + workload.stopping === 0;

/** How many times it failed, and when: `6 failures since 14:02, last at 14:09`. */
function times({ count, since, at }: Failure, now: number): string {
    const [first, last] = [time(since, now), time(at, now)];
    if (count === 1) return `Failed at ${last}`;
    return first === last ? `${count} failures at ${last}`
        : `${count} failures since ${first}, last at ${last}`;
}

/** Why a workload failed and, less important, how often and what it waits for. */
export function failureWords(
    failure: Failure, workload: Workload, now: number,
): { note: string; more?: string } {
    const why = whyWaiting(workload);
    const told = [times(failure, now), why && `Waiting: ${why}`].filter(Boolean);
    // Without a reason the times are all there is to say.
    const note = failure.reason ? oneLine(failure.reason) : told.shift()!;
    return { note, ...(told.length > 0 && { more: told.join('. ') }) };
}

/** `more` goes under the note, in grey. */
export function deploymentNote(
    group: Group | undefined, workload: Workload, now: number,
): Note & { more?: string } {
    const rows = group?.rows ?? [];
    if (noReplicas(workload)) return { note: `Revision ${workload.template_revision}` };
    const [failure] = openFailures([workload], group ? [group] : [], now);
    if (failure) return { tone: 'bad', ...failureWords(failure, workload, now) };
    const why = whyWaiting(workload);
    if (why) return { note: `Waiting: ${why}` };
    const told = headline({ workloads: [workload], failures: [], now });
    // Anything but "all is fine" is something going on.
    return told.tone === 'good' ? revisionNote(rows, workload, now) : told;
}

export function jobWords(
    workload: Workload, runs: Run[], now: number,
): Note & { fact: string; progress?: number } {
    const { state, chip, detail, progress } = jobRow(workload, runs, now);
    const words = (note: string, tone?: 'bad') => ({ fact: state, note, tone });
    if (state === 'Never run') return words('');
    if (state === 'Running') {
        const running = words(chip ? `Since ${chip}` : '');
        if (progress === undefined) return running;
        return { ...running, fact: `${state}, ${progress}%`, progress };
    }
    if (state === 'Waiting') return words(whyWaiting(workload) || (detail ?? ''));
    if (state === 'Done') {
        const done = chip ? `done at ${chip}` : '';
        if (detail) return words(`Ran ${detail}, ${done}`);
        return words(done && `D${done.slice(1)}`);
    }
    // The row of the Overview has the reason of a failure only.
    const why = detail ?? (workload.reason ? oneLine(workload.reason) : undefined);
    const reached = state === 'Failed' && workload.progress != null
        && `reached ${workload.progress}%`;
    const end = [why, chip && `at ${chip}`, reached].filter(Boolean).join(', ');
    return words(end && end[0]!.toUpperCase() + end.slice(1),
        state === 'Failed' ? 'bad' : undefined);
}

/** What the next run of a Job would use is not what the last one, or this one, uses. */
export function editedNote(workload: Workload): string | null {
    if (!workload.edited_since_run) return null;
    return isOpen(workload) ? 'Settings changed: the next run uses them'
        : neverRan(workload) ? null : 'Settings changed since this run';
}

export interface Sent {
    target: number;
    /** A reading made after the answer has arrived. */
    read: boolean;
}

export interface ScaleView {
    /** What the stepper shows, and the most it can. */
    value: number;
    max: number;
    /** Worker slots that would be left to the other workloads. */
    left: string;
    label: string;
    /** Whether the button would send something. */
    ready: boolean;
}

/** What is asked before the last replicas of a Deployment go. */
export function zeroQuestion({ name }: Workload, workloads: Workload[]): string {
    const question = `Scale ${name} to 0? None of its replicas will run.`;
    const others = workloads.some(item => item.name !== name && (
        isOpen(item) || (item.desired_replicas ?? 0) > 0));
    // `may`: whether it ends is up to its run mode, which the console is not told.
    return others ? question
        : `${question} Nothing else is running, so the orchestrator may end.`;
}

/** What is going on after a scale, from what the orchestrator reports. */
function progress(workload: Workload): string {
    const { desired_replicas, ready, active, stopping } = workload;
    const desired = desired_replicas ?? 0;
    const ending = Math.max(stopping, active - desired);
    if (ending > 0) return `Stopping ${plural(ending)}`;
    if (desired <= ready) return 'Scale';
    const needed = awaited(workload);
    if (needed && !onTheirWay(workload)) return `Waiting for ${needed}`;
    const starting = desired - ready - slotWaiters(workload);
    return starting > 0 ? `Starting ${plural(starting)}` : 'Waiting for a slot';
}

function slotsLeft(count: number): string {
    if (count <= 0) return 'No worker slots left';
    return `${count} worker ${count === 1 ? 'slot' : 'slots'} left for other workloads`;
}

/** What the line under the button says of a choice that no longer fits. */
function onlyFree(count: number): string {
    if (count <= 0) return 'No worker slots are free';
    return count === 1 ? 'Only 1 worker slot is free' : `Only ${count} worker slots are free`;
}

export function scaleView({ workload, workloads, slots, chosen, sent }: {
    workload: Workload;
    workloads: Workload[];
    slots: { used: number; total: number };
    chosen: number | null;
    sent: Sent | null;
}): ScaleView {
    const desired = workload.desired_replicas ?? 0;
    const value = chosen ?? desired;
    // Those waiting for a slot will take the next ones; a retry of another has not
    // asked yet, one of this workload is part of what is asked here.
    const free = slots.total - slots.used - workloads.reduce((sum, item) =>
        sum + (item.name === workload.name ? item.queued : slotWaiters(item)), 0);
    const max = desired + Math.max(0, free);
    const view = { value, max, left: slotsLeft(free + desired - value) };
    if (sent && !sent.read) return { ...view, label: `Scale to ${sent.target}`, ready: false };
    if (sent && !settled(workload)) return { ...view, label: progress(workload), ready: false };
    if (value === desired) return { ...view, label: 'Scale', ready: false };
    // Others took the slots after the choice, which is theirs to change.
    const fits = value <= max;
    return {
        ...view, label: `Scale to ${value}`, ready: fits,
        left: fits ? view.left : onlyFree(free),
    };
}

/** What to say of a change that was not confirmed. */
export function refusal(error: Error): string {
    if (error instanceof ApiError && error.kind === 'offline') {
        return 'No answer. The orchestrator may have done it: the figures here will tell.';
    }
    return error.message;
}
