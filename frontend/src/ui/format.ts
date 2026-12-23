// How the console writes what it reads.
import type { HistoryEvent } from '../api/types';
import { outcomeOf, type Run } from '../timeline/runs';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** `14:09` in the zone of the browser, `22 Dec 14:09` on another day than `now`. */
export function time(t: number, now: number = Date.now() / 1000, seconds = false): string {
    const date = new Date(t * 1000);
    const two = (value: number) => String(value).padStart(2, '0');
    const minutes = `${two(date.getHours())}:${two(date.getMinutes())}`;
    const clock = seconds ? `${minutes}:${two(date.getSeconds())}` : minutes;
    if (date.toDateString() === new Date(now * 1000).toDateString()) return clock;
    return `${date.getDate()} ${MONTHS[date.getMonth()]} ${clock}`;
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

function ending(workload: string, isJob: boolean, outcome: Run['outcome'], reason: string | null) {
    if (outcome === 'failed') return `${workload} failed${reason ? `, ${reason}` : ''}`;
    if (!isJob) return `${workload} stopped a replica`;
    return outcome === 'done' ? `${workload} is done` : `${workload} stopped`;
}

/**
 * What the event says, null for those no sentence is written for: an
 * `agent_error` is always followed by an end, which would repeat it.
 */
export function event(e: HistoryEvent, run?: Run): string | null {
    const workload = e.data.workload ?? run?.workload;
    if (workload === undefined) return null;
    const isJob = e.data.workload_type ? e.data.workload_type === 'job' : run?.isJob === true;
    if (e.event_name === 'agent_registered') {
        return isJob ? `${workload} started` : `${workload} started a replica`;
    }
    if (e.event_name !== 'agent_terminated') return null;
    const outcome = e.data.outcome ? outcomeOf(e.data.outcome) : run?.outcome ?? 'stopped';
    return ending(workload, isJob, outcome, e.data.reason || run?.reason || null);
}
