// What happened, told from the events that have a sentence: History and the
// Overview say the same words of the same events.
import type { HistoryEvent } from '../api/types';
import { outcomeOf } from '../timeline/runs';
import { event, replaced } from '../ui/format';
import { isQuoted, named } from './shownEvents';

/** Seconds from one event to the next for the two to be one row. */
const TOGETHER = 5;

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

/** Whether the two tell of one Deployment at one moment, neither of them of a failure. */
function near(item: HistoryEvent, next: HistoryEvent): boolean {
    return item.data.workload === next.data.workload
        && item.data.workload_type !== 'job' && next.data.workload_type !== 'job'
        && !hasFailed(item) && !hasFailed(next)
        && Math.abs(next.t_wall - item.t_wall) <= TOGETHER;
}

/**
 * Whether `end` is that of a replica `start` takes the place of: stopped, and of an
 * older revision. False when either event names no revision.
 */
function replaces(start: HistoryEvent, end: HistoryEvent): boolean {
    return outcomeOf(end.data.outcome ?? '') === 'stopped'
        && Number(end.data.revision) < Number(start.data.revision);
}

/**
 * Whether `next` belongs to the row of `events`. A row is of starts of one
 * revision, of ends, or of a rollout: both, the ends replaced by the starts.
 */
function joins(events: HistoryEvent[], next: HistoryEvent): boolean {
    if (!near(events.at(-1)!, next)) return false;
    const start = events.find(isStart);
    if (!isStart(next)) return !start || replaces(start, next);
    if (start) return start.data.revision === next.data.revision;
    // Once for a row, which has a start from then on.
    return events.every(end => replaces(next, end));
}

/** The rows of `events`, oldest first, those that start or stop together in one. */
export function happened(events: HistoryEvent[]): Row[] {
    const rows: Row[] = [];
    for (const item of events) {
        if (event(item) === null) continue;
        const last = rows.at(-1);
        if (last && joins(last.events, item)) last.events.push(item);
        else rows.push({ seq: item.seq, events: [item] });
    }
    return rows;
}

/** `happened(events).slice(-count)`, reading no further back than that takes. */
export function latest(events: HistoryEvent[], count: number): Row[] {
    const back: HistoryEvent[] = [];
    // No row goes across two that are not near, so each of these runs has one or more.
    let runs = 0;
    for (let i = events.length - 1; i >= 0; i -= 1) {
        const item = events[i]!;
        if (event(item) === null) continue;
        const after = back.at(-1);
        if (!after || !near(item, after)) {
            if (runs === count) break;
            runs += 1;
        }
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
