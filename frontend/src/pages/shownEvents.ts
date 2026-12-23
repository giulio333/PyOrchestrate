// Which of the events held the History page shows.
import type { HistoryEvent } from '../api/types';

const PAGE = 200;

/**
 * How a name is tested: one that has `text` in it, whatever the case, or between
 * double quotes the whole name, as it is.
 */
function named(text: string): (agent: string) => boolean {
    if (text.length > 1 && text.startsWith('"') && text.endsWith('"')) {
        const whole = text.slice(1, -1);
        return agent => agent === whole;
    }
    const part = text.toLowerCase();
    return agent => agent.toLowerCase().includes(part);
}

/** The events of the agents asked for by `agent`, and of that type. */
export function matching(
    events: HistoryEvent[], agent: string, type: string | null,
): HistoryEvent[] {
    if (!agent && type === null) return events;
    const matches = named(agent);
    return events.filter(item => (type === null || item.event_name === type)
        && (!agent || (item.agent !== null && matches(item.agent))));
}

/** How many events of each type, in an order that does not move with them. */
export function typeCounts(events: HistoryEvent[], chosen: string | null): [string, number][] {
    const counts = new Map<string, number>(chosen === null ? [] : [[chosen, 0]]);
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
 * Where what is shown begins, in events held oldest first. `from` is the `seq` of
 * the oldest one shown, so that newer events add to the list and drop nothing.
 */
export function shownFrom(events: HistoryEvent[], from: number | null): number {
    if (from === null) return Math.max(0, events.length - PAGE);
    const at = events.findIndex(item => item.seq >= from);
    return at < 0 ? events.length : at;
}

/** The `seq` to show from to have the older events before `start` as well. */
export function older(events: HistoryEvent[], start: number): number {
    return events[Math.max(0, start - PAGE)]!.seq;
}
