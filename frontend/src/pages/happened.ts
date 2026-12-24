// What happened, told from the events that have a sentence: History and the
// Overview say the same words of the same events.
import type { HistoryEvent } from '../api/types';
import { outcomeOf } from '../timeline/runs';
import { event } from '../ui/format';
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

/** Whether `next`, the one right after `item`, says the same of another replica. */
function joins(item: HistoryEvent, next: HistoryEvent): boolean {
    return item.event_name === next.event_name
        && item.data.workload === next.data.workload
        && item.data.workload_type !== 'job' && next.data.workload_type !== 'job'
        && !hasFailed(item) && !hasFailed(next)
        && Math.abs(next.t_wall - item.t_wall) <= TOGETHER;
}

/** The rows of `events`, oldest first, those that start or stop together in one. */
export function happened(events: HistoryEvent[]): Row[] {
    const rows: Row[] = [];
    for (const item of events) {
        if (event(item) === null) continue;
        const last = rows.at(-1);
        if (last && joins(last.events.at(-1)!, item)) last.events.push(item);
        else rows.push({ seq: item.seq, events: [item] });
    }
    return rows;
}

/** `happened(events).slice(-count)`, reading no further back than that takes. */
export function latest(events: HistoryEvent[], count: number): Row[] {
    const back: HistoryEvent[] = [];
    let rows = 0;
    for (let i = events.length - 1; i >= 0; i -= 1) {
        const item = events[i]!;
        if (event(item) === null) continue;
        const after = back.at(-1);
        if (!after || !joins(item, after)) {
            if (rows === count) break;
            rows += 1;
        }
        back.push(item);
    }
    return happened(back.reverse());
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

export const sentence = ({ events }: Row): string => event(events[0]!, events.length)!;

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
