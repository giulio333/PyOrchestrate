// What is written over the lines: their errors, and the capabilities of those that are lit.
import type { Layout } from './layout';
import type { Lit } from './lighting';
import type { Line, MapModel, Trouble } from './model';

export interface Label {
    id: string;
    x: number;
    y: number;
    marks: Trouble[];
    capabilities: string[];
    isLit: boolean;
}

const KINDS = ['failed', 'expected'] as const;

/** One mark for each kind of error, however many lines run together. */
function marksOf(lines: Line[]): Trouble[] {
    const found = lines.flatMap(({ trouble }) => trouble ?? []);
    return KINDS.flatMap(kind => {
        const counts = found.filter(item => item.kind === kind).map(item => item.count);
        return counts.length ? [{ kind, count: counts.reduce((a, b) => a + b) }] : [];
    });
}

/** `open`: also the names of what a client can call. */
export function labelsOf(
    { lines }: MapModel, placed: Layout, lit: Lit | null, open: boolean,
): Label[] {
    // The lines of the clients to one Service are drawn one over the other.
    const together = new Map<string, Line[]>();
    for (const line of lines) {
        if (line.kind !== 'call' && line.kind !== 'open') continue;
        const { x, y } = placed.lines[line.id]!.label;
        const place = line.kind === 'open' ? `${x} ${y}` : line.id;
        together.set(place, [...together.get(place) ?? [], line]);
    }
    return [...together.values()].map(group => {
        const { id, kind } = group[0]!;
        const shown = group.filter(line => lit?.lines.has(line.id));
        // Of an agent its own calls matter: that anyone may call it is said below.
        const named = kind === 'call' || open ? shown : [];
        return {
            id, ...placed.lines[id]!.label, marks: marksOf(shown.length ? shown : group),
            capabilities: [...new Set(named.flatMap(line => line.capabilities))],
            isLit: shown.length > 0,
        };
    }).filter(({ marks, capabilities }) => marks.length > 0 || capabilities.length > 0);
}
