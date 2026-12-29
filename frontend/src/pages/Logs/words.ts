// What the Logs page says besides the lines.
import type { Gap, Item, LogFilters, LogsState } from '../../api/logs';
import type { EngineState } from '../../api/state';
import type { LogLine } from '../../api/types';
import { clock, day } from '../../ui/format';

export type Tone = 'debug' | 'info' | 'warning' | 'error' | 'critical';

const TONES: [number, Tone][] = [[50, 'critical'], [40, 'error'], [30, 'warning'], [20, 'info']];

/** By the number, and not by the name: an agent may have levels of its own. */
export const toneOf = ({ level_no }: LogLine): Tone =>
    TONES.find(([from]) => level_no >= from)?.[1] ?? 'debug';

/** Each with those above it. */
export const levelNames: { value: LogFilters['level']; label: string }[] = [
    { value: '', label: 'All' },
    { value: 'info', label: 'Info' },
    { value: 'warning', label: 'Warnings' },
    { value: 'error', label: 'Errors' },
];

export const counted = (count: number, what: string) => `${count} ${what}${count === 1 ? '' : 's'}`;

export function gapWords({ why, count, agent }: Gap): string {
    return `${counted(count, 'line')}${agent === null ? '' : ` of ${agent}`} ${why}`;
}

/** What to know after the oldest line. */
export function endWords({ restarted, earlier, filters }: LogsState): string[] {
    const words = [];
    if (earlier) {
        words.push(filters.level === 'error'
            ? 'The last 100 errors of each agent are kept. The others are only in the log files, if they are on'
            : 'Earlier lines are only in the log files, if they are on');
    }
    if (restarted) {
        words.push('The orchestrator was started again. The lines from before are only in the log files, if they are on');
    }
    return words;
}

/** Whether the lines are all of the same agent, whose name then tells nothing. */
export const ofOneAgent = (items: Item[]) =>
    new Set(items.flatMap(item => item.kind === 'line' ? [item.line.agent] : [])).size < 2;

export type Row = Item | { kind: 'day'; id: string; text: string };

/** The items, each day named before its first line; of today only after another. */
export function withDays(items: Item[], now: number): Row[] {
    const rows: Row[] = [];
    let last = new Date(now * 1000).toDateString();
    for (const item of items) {
        if (item.kind === 'line') {
            const { t } = item.line;
            const date = new Date(t * 1000).toDateString();
            if (date !== last) rows.push({ kind: 'day', id: `day ${item.id}`, text: day(t, now) });
            last = date;
        }
        rows.push(item);
    }
    return rows;
}

/** When a line was written, to the millisecond: many come within a second. */
export const stamp = (t: number) =>
    `${clock(t, true)}.${String(new Date(t * 1000).getMilliseconds()).padStart(3, '0')}`;

/** What to say of a line longer than what is kept; the trace of a crash is in no file. */
export function cutWords({ cut, trace }: LogLine): string | null {
    if (!cut) return null;
    return trace === null ? 'Shortened. The log file, if it is on, has all of it' : 'Shortened';
}

/** A row as text: on the page it is in pieces, and the name of its agent is cut. */
export function copied(row: Row): string {
    if (row.kind === 'gap') return gapWords(row);
    if (row.kind === 'day') return row.text;
    const { t, level, agent, message, trace } = row.line;
    return [`${stamp(t)} ${level} ${agent} ${message}`, trace].filter(Boolean).join('\n');
}

export interface Empty {
    text: string;
    hint?: string;
    /** The filters are the reason, and can be taken off. */
    clear: boolean;
}

/** Why there is no line. */
export function emptyWords({ last, filters }: LogsState, { agents }: EngineState): Empty {
    const { workload, agent } = filters;
    if (last.count > 0) return { text: 'No lines match', clear: true };
    const chosen = agent || workload;
    const collected = `Agents write here with self.logger. Lines from ${last.level} up are collected`;
    if (!chosen) return { text: 'No lines yet', hint: collected, clear: false };
    const runs = agents.some(item => item.alive
        && (agent ? item.agent_name === agent : item.workload === workload));
    if (runs) return { text: `No lines of ${chosen} yet`, hint: collected, clear: false };
    return {
        text: `No lines of ${chosen} are kept`,
        hint: 'Those of an agent that ended a while ago are only in its log file, if it is on',
        clear: true,
    };
}
