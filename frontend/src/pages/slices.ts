// The chosen range in a few equal parts, for the drawing beside the title of the Overview:
// how many agents ran, what failed and what changed.
import type { Run } from '../timeline/runs';
import { time } from '../ui/format';
import { dated, hasFailed, type Row, sentence } from './happened';

/** So few that each mark can be told from the next, however long the range. */
const PARTS = 20;
// What is told of a moment, on one line; the rest is counted.
const TOLD = 2;

export interface Slice {
    /** The time it starts, the same from one reading to the next. */
    key: number;
    /** The time it ends, which is not after now. */
    to: number;
    /** The agents that run at its start, and at its end. */
    before: number;
    count: number;
    failed: Run[];
    /** What History has a row for, and is no failure. */
    changed: Row[];
}

interface Span {
    now: number;
    range: number;
    /** When the history begins, null when none of it was dropped. */
    since: number | null;
}

/** Where there is something to tell: the start of the range, or of what is known. */
function beginning(runs: Run[], { now, range, since }: Span): number {
    const starts = runs.map(({ from }) => from ?? -Infinity);
    return Math.max(now - range, since ?? Math.min(now, ...starts));
}

/** The parts from the first that has something to now, never none. */
export function slicesOf(runs: Run[], rows: Row[], span: Span): Slice[] {
    const { now } = span;
    const begin = beginning(runs, span);
    // Whole seconds, and on round times: what a part holds does not change as time goes.
    const width = Math.max(1, Math.ceil((now - begin) / PARTS));
    const first = Math.floor(begin / width);
    const running = (t: number) => runs.filter(run =>
        (run.from ?? -Infinity) <= t && (run.to ?? Infinity) > t).length;
    let before = running(begin);
    const slices = Array.from({ length: Math.floor(now / width) - first + 1 }, (_, i): Slice => {
        const to = Math.min(now, (first + i + 1) * width);
        const slice = {
            key: (first + i) * width, to, before, count: running(to), failed: [], changed: [],
        };
        before = slice.count;
        return slice;
    });
    // The first part may start before the range does.
    const at = (t: number) => (t < begin ? undefined : slices[Math.floor(t / width) - first]);
    for (const run of runs) {
        if (run.outcome === 'failed') at(run.to!)?.failed.push(run);
    }
    for (const row of rows) {
        if (!row.events.some(hasFailed)) at(dated(row).t_wall)?.changed.push(row);
    }
    return slices;
}

/**
 * The index of the part that has the time, -1 when none does. A part is remembered by its
 * end: in the first minutes the parts grow, and what was read is then in another.
 */
export function partAt(slices: Slice[], t: number | null): number {
    return t === null || t < slices[0]!.key ? -1 : slices.findIndex(({ to }) => to >= t);
}

/** `web failed 2 times`, one for each workload. */
function failures(failed: Run[]): string[] {
    const counts = new Map<string, number>();
    for (const { workload } of failed) counts.set(workload, (counts.get(workload) ?? 0) + 1);
    return [...counts].map(([name, count]) =>
        `${name} failed${count > 1 ? ` ${count} times` : ''}`);
}

/** The heading of the page while the part is read. */
export function momentOf({ to, count, failed, changed }: Slice, now: number) {
    const told = [...failures(failed), ...changed.map(sentence)];
    const more = told.length - TOLD;
    return {
        fact: `${count || 'No'} ${count === 1 ? 'agent' : 'agents'} at ${time(to, now)}`,
        note: told.length
            ? told.slice(0, TOLD).join(', ') + (more > 0 ? ` and ${more} more` : '')
            : 'Nothing changed',
        ...(failed.length > 0 && { tone: 'bad' as const }),
    };
}

/**
 * The number of agents at the top of the drawing: the worker slots, so that the room over
 * the line is of the free ones, unless they are so many that the line would lie flat.
 */
export function ceiling(slices: Slice[], total: number): number {
    const most = Math.max(1, ...slices.flatMap(({ before, count }) => [before, count]));
    return 2 * most >= total ? Math.max(total, most) : most * 1.1;
}

/** A smooth path from the first point to the last, never over or under the two it joins. */
export function curve(points: [number, number][]): string {
    const slope = (i: number) => {
        const [a, b, c] = [points[i - 1], points[i]!, points[i + 1]];
        if (!a || !c) return 0;
        const [before, after] = [(b[1] - a[1]) / (b[0] - a[0]), (c[1] - b[1]) / (c[0] - b[0])];
        return before * after <= 0 ? 0 : (2 * before * after) / (before + after);
    };
    return points.slice(1).map(([x1, y1], i) => {
        const [x0, y0] = points[i]!;
        const third = (x1 - x0) / 3;
        return `C${x0 + third} ${y0 + slope(i) * third} ${x1 - third} ${y1 - slope(i + 1) * third} ${x1} ${y1}`;
    }).join(' ');
}
