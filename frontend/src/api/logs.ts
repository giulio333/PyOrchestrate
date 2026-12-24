// Read what the agents write, adding to the lines already held.
import { request } from './client';
import type { LogLine, LogsAnswer } from './types';

/** Which lines to read; '' where nothing is asked. */
export interface LogFilters {
    workload: string;
    agent: string;
    level: '' | 'info' | 'warning' | 'error';
    text: string;
}

/** Lines that are missing, in the place where they are. */
export interface Gap {
    kind: 'gap';
    id: string;
    /** Lost by the agent, or left behind by the page. */
    why: 'not received' | 'skipped';
    count: number;
    /** null when nobody knows whose they are. */
    agent: string | null;
}

export type Item = { kind: 'line'; id: string; line: LogLine } | Gap;

export interface LogsState {
    /** One object from the first reading on: the same choice made again is another. */
    filters: LogFilters;
    /** The oldest first. The same array until something is new. */
    items: Item[];
    /** Lines read so far, those that went too. */
    arrived: number;
    /** They are those since the orchestrator was started again. */
    restarted: boolean;
    /** There were others before these. */
    earlier: boolean;
    /** What the last answer told, besides its lines. */
    last: Omit<LogsAnswer, 'lines'>;
}

/** The lines a page holds: beyond them the oldest go. */
export const MAX_LINES = 5000;

export function logsPath(filters: LogFilters, previous: LogsState | null): string {
    const { workload, agent, level, text } = filters;
    const { last } = previous ?? {};
    const asked = Object.entries({
        workload, agent, min_level: level.toUpperCase(), text,
        after_seq: last ? String(last.last_seq) : '',
        after_count: last ? String(last.count) : '',
    }).filter(([, value]) => value);
    return asked.length ? `/api/logs?${new URLSearchParams(asked)}` : '/api/logs';
}

/** Add what is missing, to what was missing there already if there is no line between. */
function pushGap(items: Item[], gap: Gap): void {
    if (gap.count <= 0) return;
    for (let at = items.length - 1; at >= 0; at -= 1) {
        const item = items[at]!;
        if (item.kind !== 'gap') break;
        if (item.why === gap.why && item.agent === gap.agent) {
            items[at] = { ...item, count: item.count + gap.count };
            return;
        }
    }
    items.push(gap);
}

/** Whether there were lines before the first ones read: false where it is not known. */
function beforeTheFirst({ lines, ...told }: LogsAnswer, { level, text }: LogFilters): boolean {
    if (told.skipped > 0) return true;
    // The counts are of any text.
    if (text) return false;
    const { count, errors, warnings } = told;
    return { '': count, info: 0, warning: errors + warnings, error: errors }[level] > lines.length;
}

/** The last MAX_LINES lines, without the gaps before them; the same array if it can. */
function withinRoom(items: Item[]): Item[] {
    let left = MAX_LINES;
    for (let at = items.length - 1; at >= 0; at -= 1) {
        if (items[at]!.kind === 'line') left -= 1;
        if (left > 0) continue;
        return items.slice(0, at).some(item => item.kind === 'line') ? items.slice(at) : items;
    }
    return items;
}

/** The items of an answer after those there were. */
function added(previous: LogsState | null, answer: LogsAnswer, filters: LogFilters): Item[] {
    const { lines, last_seq, skipped } = answer;
    const items = [...previous?.items ?? []];
    // At first, those left out are what comes before and not a hole.
    if (previous) {
        pushGap(items, {
            kind: 'gap', id: `skipped ${last_seq}`, why: 'skipped', count: skipped, agent: null,
        });
    }
    const lost = { kind: 'gap', why: 'not received' } as const;
    const told = lines.reduce((sum, line) => sum + line.not_received, 0);
    // The line that told of the others is not among these.
    const others = answer.not_received - (previous?.last.not_received ?? 0) - told;
    pushGap(items, { ...lost, id: `lost ${last_seq}`, count: others, agent: filters.agent || null });
    for (const line of lines) {
        const { seq, not_received: count, agent } = line;
        pushGap(items, { ...lost, id: `lost before ${seq}`, count, agent });
        items.push({ kind: 'line', id: String(seq), line });
    }
    return items;
}

/** Join an answer to what was held. */
export function joined(
    previous: LogsState | null, answer: LogsAnswer, filters: LogFilters,
): LogsState {
    const { lines, ...last } = answer;
    const all = added(previous, answer, filters);
    const items = withinRoom(all);
    const same = previous && all.length === previous.items.length
        && all.every((item, at) => item === previous.items[at]);
    return {
        filters: previous?.filters ?? { ...filters },
        items: same ? previous.items : items,
        arrived: (previous?.arrived ?? 0) + lines.length,
        restarted: previous?.restarted ?? false,
        earlier: (previous ? previous.earlier : beforeTheFirst(answer, filters)) || items !== all,
        last,
    };
}

/** Read what came after `previous`, or all there is without it. */
export async function readLogs(
    previous: LogsState | null, filters: LogFilters, signal: AbortSignal,
): Promise<LogsState> {
    const ask = (after: LogsState | null) =>
        request<LogsAnswer>(logsPath(filters, after), undefined, signal);
    const answer = await ask(previous);
    if (!previous || answer.instance === previous.last.instance) {
        return joined(previous, answer, filters);
    }
    // Another orchestrator counts from the start: its first lines may have been left out.
    const state = joined(null, await ask(null), filters);
    return { ...state, filters: previous.filters, restarted: true };
}

/** How many lines came after `held` was shown. */
export function newSince(held: LogsState, now: LogsState): number {
    return held.last.instance === now.last.instance ? now.arrived - held.arrived : now.arrived;
}
