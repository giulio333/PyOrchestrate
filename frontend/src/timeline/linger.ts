// What has left the drawing stays for as long as it takes to close or to slide
// out of sight.
import { useEffect, useState } from 'react';
import { duration } from '../ui/motion';
import type { Group, Row, Run } from './runs';

/** `until` is the time of `performance.now()` at which a departed one goes. */
export type KeptRow = Row & { until: number | null };
export type KeptGroup = Omit<Group, 'rows'> & { rows: KeptRow[]; until: number | null };

/** `next`, with what only `previous` has put back after its old neighbour. */
function merge<T>(previous: T[], next: T[], key: (item: T) => unknown): T[] {
    const merged = [...next];
    const indexOf = (item: T) => merged.findIndex(other => key(other) === key(item));
    let after = 0;
    for (const item of previous) {
        const found = indexOf(item);
        if (found < 0) merged.splice(after, 0, item);
        after = indexOf(item) + 1;
    }
    return merged;
}

interface Keeping {
    until: number;
    /** Whether the runs that left a row stay too: they do while the range slides. */
    runs: boolean;
}

function keepRows(previous: KeptRow[], next: Row[], { until, runs }: Keeping): KeptRow[] {
    const before = new Map(previous.map(row => [row.place, row]));
    const now: KeptRow[] = next.map(row => {
        const old: Run[] = (runs && before.get(row.place)?.runs) || [];
        return { place: row.place, runs: merge(old, row.runs, run => run.id), until: null };
    });
    const present = new Set(next.map(row => row.place));
    const marked = previous.map(row =>
        (present.has(row.place) ? row : { ...row, until: row.until ?? until }));
    return merge(marked, now, row => row.place);
}

export function keepGone(previous: KeptGroup[], next: Group[], keeping: Keeping): KeptGroup[] {
    const before = new Map(previous.map(group => [group.name, group]));
    const now: KeptGroup[] = next.map(group => ({
        ...group,
        rows: keepRows(before.get(group.name)?.rows ?? [], group.rows, keeping),
        until: null,
    }));
    const present = new Set(next.map(group => group.name));
    const marked = previous.map(group => (present.has(group.name) ? group : {
        ...group,
        rows: keepRows(group.rows, [], keeping),
        until: group.until ?? keeping.until,
    }));
    return merge(marked, now, group => group.name);
}

const stays = ({ until }: { until: number | null }, now: number) =>
    until === null || until > now;

function prune(kept: KeptGroup[], now: number): KeptGroup[] {
    return kept.filter(group => stays(group, now)).map(group => ({
        ...group, rows: group.rows.filter(row => stays(row, now)),
    }));
}

/** When the next departed one is to go, Infinity if none is. */
function soonest(kept: KeptGroup[]): number {
    const all = kept.flatMap(group => [group.until, ...group.rows.map(row => row.until)]);
    return Math.min(...all.map(until => until ?? Infinity));
}

/**
 * The groups to draw. With `still` nothing lingers: what has gone leaves at once.
 */
export function useLingering(
    groups: Group[], { sliding, still }: { sliding: boolean; still: boolean },
): KeptGroup[] {
    const draw = (previous: KeptGroup[]) => ({
        groups,
        sliding,
        kept: keepGone(still ? [] : previous, groups, {
            until: performance.now() + duration('--time-row'), runs: sliding && !still,
        }),
    });
    const [state, setState] = useState(() => draw([]));
    if (state.groups !== groups || state.sliding !== sliding) setState(draw(state.kept));
    const { kept } = state;
    useEffect(() => {
        const next = soonest(kept);
        if (next === Infinity) return;
        const timer = setTimeout(() => setState(old =>
            ({ ...old, kept: prune(old.kept, performance.now()) })),
        next - performance.now() + 20);
        return () => clearTimeout(timer);
    }, [kept]);
    return kept;
}
