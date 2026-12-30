// What happened, told from the events that have a sentence: History and the
// Overview say the same words of the same events.
import type { HistoryEvent } from '../api/types';
import { sameId } from '../timeline/runs';
import { event, replaced, time } from '../ui/format';
import { isLoop, joinLoops } from './loops';
import { isStart, outcome, replacements } from './replacements';
import { isQuoted, named } from './shownEvents';
import { GIVE_WAY_S } from './workloadPage';

/** Seconds from one start to the next, or from one stop, for the two to be one row. */
const TOGETHER = 5;
// A step of a rollout waits for the replica before it to be ready.
const ROLLOUT = GIVE_WAY_S;

/** One line of a list of events; most are of one event. */
export interface Row {
    /** Of its first event, so that one more leaves it the same row. */
    seq: number;
    /** The `seq` of the event that gives the row its time and its place: the first, or the last failure. */
    place: number;
    /** Oldest first, never empty. */
    events: HistoryEvent[];
}

/** Whether the event is the end of a run that failed. */
export const hasFailed = (item: HistoryEvent): boolean => outcome(item) === 'failed';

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

/** Whether two starts, or two ends, are of one scale. */
const together = (item: HistoryEvent, next: HistoryEvent): boolean =>
    Math.abs(next.t_wall - item.t_wall) <= TOGETHER && isStart(item) === isStart(next)
    && (isStart(item) ? item.data.revision === next.data.revision
        : outcome(item) === outcome(next));

/** By workload what follows each other, with nothing in between that ends its rows. */
function stretchesOf(told: HistoryEvent[]): HistoryEvent[][] {
    const all: HistoryEvent[][] = [];
    const last = new Map<string, HistoryEvent[]>();
    for (const item of told) {
        const stretch = last.get(item.data.workload!);
        const before = stretch?.at(-1);
        // A run that ended by itself ends them too.
        if (before && near(before, item)
            && (outcome(before) === 'done') === (outcome(item) === 'done')) {
            stretch!.push(item);
            continue;
        }
        const next = [item];
        all.push(next);
        last.set(item.data.workload!, next);
    }
    return all;
}

/** The rows of a stretch: of the pairs of each rollout, and of what is left of a scale. */
function rowsOf(stretch: HistoryEvent[]): Row[] {
    const rows: Row[] = [];
    const last = new Map<string | undefined, Row>();
    const paired = replacements(stretch, ROLLOUT);
    for (const item of stretch) {
        const brings = paired.get(item);
        const row = last.get(brings);
        const joins = brings === undefined ? together : near;
        if (row && joins(row.events.at(-1)!, item)) {
            row.events.push(item);
            continue;
        }
        const next = { seq: item.seq, place: item.seq, events: [item] };
        rows.push(next);
        last.set(brings, next);
    }
    return rows;
}

/**
 * The rows of `events`, in the order of their places, whatever other workloads did
 * between two of one row.
 */
export function happened(events: HistoryEvent[]): Row[] {
    return joinLoops(stretchesOf(events.filter(item => event(item) !== null)).flatMap(rowsOf));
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
export const isRollout = (row: Row): boolean =>
    !isLoop(row) && row.events.some(isStart) && !row.events.every(isStart);

/** The event that gives the row its time. */
export const dated = ({ place, events }: Row): HistoryEvent =>
    events.find(item => item.seq === place)!;

/** `web failed 6 times since 14:02, ConnectionError: refused`. */
function looping({ events }: Row): string {
    const failures = events.filter(hasFailed);
    const [first, last] = [failures[0]!, failures.at(-1)!];
    const { workload, reason } = last.data;
    const [since, until] = [time(first.t_wall, last.t_wall), time(last.t_wall, last.t_wall)];
    return `${workload} failed ${failures.length} times${since === until ? '' : ` since ${since}`}`
        + (reason ? `, ${reason}` : '');
}

/** The sentence of a row. A rollout counts the replicas that have both happened. */
export function sentence(row: Row): string {
    const { events } = row;
    if (isLoop(row)) return looping(row);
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
