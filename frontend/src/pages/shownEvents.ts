// Which of the events held the History page shows.
import { CALL } from '../api/state';
import type { HistoryEvent } from '../api/types';

const PAGE = 200;

/** A name between double quotes is one asked for whole. */
export const isQuoted = (text: string): boolean =>
    text.length > 1 && text.startsWith('"') && text.endsWith('"');

/**
 * How a name is tested: one that has `text` in it, whatever the case, or between
 * double quotes the whole name, as it is.
 */
export function named(text: string): (name: string) => boolean {
    if (isQuoted(text)) {
        const whole = text.slice(1, -1);
        return name => name === whole;
    }
    const part = text.toLowerCase();
    return name => name.toLowerCase().includes(part);
}

/** The events of the agents asked for by `agent`, and of that type. */
export function matching(
    events: HistoryEvent[], agent: string, type: string | null,
): HistoryEvent[] {
    if (!agent && type === null) return events;
    const matches = named(agent);
    // Of a call also who made it.
    const names = ({ agent: own, event_name, data }: HistoryEvent) =>
        [own, event_name === CALL ? data.caller : null];
    return events.filter(item => (type === null || item.event_name === type)
        && (!agent || names(item).some(name => name != null && matches(name))));
}

/**
 * How many events of each type, in an order that does not move with them. `calls` are
 * those to the Services, where they are not among `events`.
 */
export function typeCounts(
    events: HistoryEvent[], chosen: string | null, calls = 0,
): [string, number][] {
    const counts = new Map<string, number>(chosen === null ? [] : [[chosen, 0]]);
    if (calls) counts.set(CALL, calls);
    for (const { event_name } of events) {
        counts.set(event_name, (counts.get(event_name) ?? 0) + 1);
    }
    // Whatever the case, and the same in every browser.
    const before = (a: string, b: string) => {
        const [x, y] = [a.toLowerCase(), b.toLowerCase()];
        return x === y ? a < b : x < y;
    };
    return [...counts].sort(([a], [b]) => (before(a, b) ? -1 : 1));
}

/**
 * Where what is shown begins, in rows held oldest first. `from` is the `place` of
 * the oldest one shown, so that newer rows add to the list and drop nothing.
 */
export function shownFrom(rows: { place: number }[], from: number | null): number {
    if (from === null) return Math.max(0, rows.length - PAGE);
    const at = rows.findIndex(item => item.place >= from);
    return at < 0 ? rows.length : at;
}

/** The `place` to show from to have the older rows before `start` as well. */
export function older(rows: { place: number }[], start: number): number {
    return rows[Math.max(0, start - PAGE)]!.place;
}
