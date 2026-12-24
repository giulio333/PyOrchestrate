// What happened, told from the events that have a sentence: History and the
// Overview say the same words of the same events.
import type { HistoryEvent } from '../api/types';
import { outcomeOf, sameId } from '../timeline/runs';
import { event, replaced } from '../ui/format';
import { isQuoted, named } from './shownEvents';
import { GIVE_WAY_S } from './workloadPage';

/** Seconds from one start to the next, or from one stop, for the two to be one row. */
const TOGETHER = 5;
// A step of a rollout waits for the replica before it to be ready.
const ROLLOUT = GIVE_WAY_S;
// A rollout stops one replica at a time and starts another, in whichever order.
const LEAD = 1;

/** One line of a list of events; most are of one event. */
export interface Row {
    /** Of its first event, so that one more leaves it the same row. */
    seq: number;
    /** Oldest first, never empty. */
    events: HistoryEvent[];
}

/** Whether the event is the end of a run that failed. */
export const hasFailed = (item: HistoryEvent): boolean =>
    outcomeOf(item.data.outcome ?? '') === 'failed';

const isStart = (item: HistoryEvent): boolean => item.event_name === 'agent_registered';

/** The name may have gone to another workload meanwhile. */
function sameWorkload({ data: a }: HistoryEvent, { data: b }: HistoryEvent): boolean {
    return a.workload === b.workload
        && (!a.workload_id || !b.workload_id || sameId(a.workload_id, b.workload_id));
}

/** Whether the two may be of one row: of one Deployment, neither a failure, close in time. */
function near(item: HistoryEvent, next: HistoryEvent): boolean {
    return sameWorkload(item, next)
        && item.data.workload_type !== 'job' && next.data.workload_type !== 'job'
        && !hasFailed(item) && !hasFailed(next)
        && Math.abs(next.t_wall - item.t_wall) <= ROLLOUT;
}

/**
 * Whether `end` is that of a replica `start` takes the place of: stopped, and of an
 * older revision. False when either event names no revision.
 */
function replaces(start: HistoryEvent, end: HistoryEvent): boolean {
    return outcomeOf(end.data.outcome ?? '') === 'stopped'
        && Number(end.data.revision) < Number(start.data.revision);
}

/** Whether two starts, or two ends, are of one scale. */
const together = (item: HistoryEvent, next: HistoryEvent): boolean =>
    Math.abs(next.t_wall - item.t_wall) <= TOGETHER
    && (isStart(item) ? item.data.revision === next.data.revision
        : outcomeOf(item.data.outcome ?? '') === outcomeOf(next.data.outcome ?? ''));

/** A row while it may still grow, and how many of its events are starts. */
interface Growing {
    row: Row;
    starts: number;
}

/**
 * Whether `next` belongs to a row of its workload: of starts, of ends, or of a
 * rollout, which has both. What a rollout does not do by itself is of a scale, and
 * has a row of its own.
 */
function joins({ row: { events }, starts }: Growing, next: HistoryEvent): boolean {
    const last = events.at(-1)!;
    if (!near(last, next)) return false;
    const ends = events.length - starts;
    if (!(isStart(next) ? ends : starts)) return together(last, next);
    const lead = starts - ends;
    if (Math.abs(lead) > LEAD || Math.abs(lead + (isStart(next) ? 1 : -1)) > LEAD) return false;
    // One of the first two: a row that has both begins with one of each.
    const start = events.slice(0, 2).find(isStart);
    if (!isStart(next)) return replaces(start!, next);
    return start ? start.data.revision === next.data.revision : replaces(next, last);
}

/**
 * The rows of `events`, in the order of their first ones. An event joins the last row
 * of its own workload, whatever others did in between.
 */
export function happened(events: HistoryEvent[]): Row[] {
    const rows: Row[] = [];
    const last = new Map<string, Growing>();
    for (const item of events) {
        if (event(item) === null) continue;
        const workload = item.data.workload!;
        const growing = last.get(workload);
        const starts = isStart(item) ? 1 : 0;
        if (growing && joins(growing, item)) {
            growing.row.events.push(item);
            growing.starts += starts;
        } else {
            const row = { seq: item.seq, events: [item] };
            rows.push(row);
            last.set(workload, { row, starts });
        }
    }
    return rows;
}

/** `happened(events).slice(-count)`, reading no further back than that takes. */
export function latest(events: HistoryEvent[], count: number): Row[] {
    const back: HistoryEvent[] = [];
    // The oldest event read of each workload, as long as one before it may be of its row.
    const open = new Map<string, HistoryEvent>();
    // No row goes across two that are not near, so between them ends one row or more.
    let closed = 0;
    for (let i = events.length - 1; i >= 0; i -= 1) {
        const item = events[i]!;
        if (event(item) === null) continue;
        const workload = item.data.workload!;
        for (const [name, after] of open) {
            const past = Math.abs(after.t_wall - item.t_wall) > ROLLOUT;
            if (name === workload ? near(item, after) : !past) continue;
            open.delete(name);
            closed += 1;
        }
        if (closed >= count) {
            if (!open.size) break;
            // Its row begins before enough others do.
            if (!open.has(workload)) continue;
        }
        open.set(workload, item);
        back.push(item);
    }
    return happened(back.reverse()).slice(-count);
}

/**
 * `happened`, giving the same rows while the events that have a sentence are the
 * same: a reading that brings only others has nothing drawn again.
 */
export function rememberRows(): (events: HistoryEvent[]) => Row[] {
    let told: HistoryEvent[] = [];
    let rows: Row[] = [];
    return events => {
        const next = events.filter(item => event(item) !== null);
        if (next.length !== told.length || next.some((item, i) => item !== told[i])) {
            told = next;
            rows = happened(next);
        }
        return rows;
    };
}

/** Whether the row is of a rollout: it has both starts and ends. */
export const isRollout = ({ events }: Row): boolean =>
    events.some(isStart) && !events.every(isStart);

/** The sentence of a row. A rollout counts the replicas that have both happened. */
export function sentence(row: Row): string {
    const { events } = row;
    if (!isRollout(row)) return event(events[0]!, events.length)!;
    const starts = events.filter(isStart);
    const { workload, revision } = starts[0]!.data;
    return replaced(workload!, Math.min(starts.length, events.length - starts.length),
        revision!);
}

/** The rows about the workloads asked for by `text`, each as it is without it. */
export function about(rows: Row[], text: string): Row[] {
    if (!text) return rows;
    const matches = named(text);
    return rows.filter(({ events }) => matches(events[0]!.data.workload!));
}

/**
 * Whether `text` asks, between quotes, for a name that none of `names` is: that
 * of an agent, which is no name of a workload.
 */
export function namesNone(text: string, names: string[]): boolean {
    return isQuoted(text) && !names.some(named(text));
}

/** In place of the rows; `since` is not null once older events have been dropped. */
export const nothing = (since: number | null): string =>
    (since === null ? 'No events yet' : 'Nothing started or stopped lately');
