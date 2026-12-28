// How the console writes what it reads.
import type { HistoryEvent } from '../api/types';
import { CALL } from '../api/state';
import { outcomeOf, type Run } from '../timeline/runs';

const MONTHS = [
    'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
    'October', 'November', 'December',
];

/** `14:09` in the zone of the browser, `14:09:32` with seconds. */
export function clock(t: number, seconds = false): string {
    const date = new Date(t * 1000);
    const two = (value: number) => String(value).padStart(2, '0');
    const minutes = `${two(date.getHours())}:${two(date.getMinutes())}`;
    return seconds ? `${minutes}:${two(date.getSeconds())}` : minutes;
}

/** `14:09`, or `22 Dec 14:09` on another day than `now`. */
export function time(t: number, now: number = Date.now() / 1000): string {
    const date = new Date(t * 1000);
    if (date.toDateString() === new Date(now * 1000).toDateString()) return clock(t);
    return `${date.getDate()} ${MONTHS[date.getMonth()]!.slice(0, 3)} ${clock(t)}`;
}

/** The day of `t` on the calendar of the browser: `Today`, `Yesterday`, `22 December`. */
export function day(t: number, now: number): string {
    const date = new Date(t * 1000);
    const today = new Date(now * 1000);
    if (date.toDateString() === today.toDateString()) return 'Today';
    // By the calendar: a day may have 23 or 25 hours.
    const before = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    if (date.toDateString() === before.toDateString()) return 'Yesterday';
    return `${date.getDate()} ${MONTHS[date.getMonth()]}`;
}

const UNITS = [['d', 86_400], ['h', 3600], ['min', 60], ['s', 1]] as const;

/** `1 min 26 s`: whole numbers, the two largest units at most. */
export function duration(seconds: number): string {
    const whole = Math.max(0, Math.floor(seconds));
    const first = UNITS.findIndex(([, size]) => whole >= size);
    if (first < 0) return '0 s';
    let rest = whole;
    const parts = UNITS.slice(first, first + 2).map(([unit, size]) => {
        const count = Math.floor(rest / size);
        rest %= size;
        return count ? `${count} ${unit}` : '';
    });
    return parts.filter(Boolean).join(' ');
}

const replicas = (count: number) => (count === 1 ? 'a replica' : `${count} replicas`);

/** The sentence of a rollout, `count` replicas into it. */
export const replaced = (workload: string, count: number, revision: string) =>
    `${workload} replaced ${replicas(count)}, now on revision ${revision}`;

interface End {
    isJob: boolean;
    outcome: Run['outcome'];
    reason: string | null;
}

function ending(workload: string, { isJob, outcome, reason }: End, count: number) {
    if (outcome === 'failed') return `${workload} failed${reason ? `, ${reason}` : ''}`;
    if (!isJob) return `${workload} stopped ${replicas(count)}`;
    return outcome === 'done' ? `${workload} is done` : `${workload} stopped`;
}

const SOURCES: Record<string, string> = {
    cli: 'The CLI', mcp: 'An AI assistant', console: 'This console', gateway: 'The gateway',
};

/** `customer called buy of orders: no_courier, Nobody is free`. */
function call({ data }: HistoryEvent): string {
    const { source, caller, service, capability, outcome, reason, error } = data;
    const who = caller ?? SOURCES[source ?? ''] ?? 'A client';
    const what = `${who} called ${capability} of ${service}`;
    if (outcome === 'ok') return what;
    if (outcome === 'interrupted') return `${what}, interrupted`;
    const why = [reason, error].filter(Boolean).join(', ') || `error ${outcome}`;
    return `${what}: ${why}`;
}

/**
 * What the event says, null for those no sentence is written for: an
 * `agent_error` is always followed by an end, which would repeat it. `count` is
 * of the replicas that started or stopped with it, this one included.
 */
export function event(e: HistoryEvent, count = 1, run?: Run): string | null {
    const workload = e.data.workload ?? run?.workload;
    if (workload === undefined) return null;
    const isJob = e.data.workload_type ? e.data.workload_type === 'job' : run?.isJob === true;
    if (e.event_name === 'agent_registered') {
        return isJob ? `${workload} started` : `${workload} started ${replicas(count)}`;
    }
    if (e.event_name !== 'agent_terminated') return null;
    const outcome = e.data.outcome ? outcomeOf(e.data.outcome) : run?.outcome ?? 'stopped';
    return ending(workload, { isJob, outcome, reason: e.data.reason || run?.reason || null }, count);
}

/** The same for an event as it was recorded, among which are the calls to the Services. */
export const recorded = (e: HistoryEvent): string | null =>
    (e.event_name === CALL ? call(e) : event(e));
