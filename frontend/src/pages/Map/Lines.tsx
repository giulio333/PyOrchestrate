// The lines of the map, under its parts. What they say is said by the parts.
import { memo } from 'react';
import type { Layout } from './layout';
import { Arrow } from './Legend';
import type { Lit } from './lighting';
import styles from './Map.module.css';
import type { Line, LineState, MapModel } from './model';

const STATES = ['live', 'called', 'possible', 'refused'] as const;
/** What is going on is drawn over the rest. */
const OVER: LineState[] = ['possible', 'called', 'refused', 'live'];
const order = (line: Line) => (line.kind === 'values' ? -1 : OVER.indexOf(line.state));

/** Where in its way a line starts: not all of them together. */
function phase(id: string): number {
    let sum = 0;
    for (const letter of id) sum = (sum * 31 + letter.charCodeAt(0)) % 997;
    return sum / 997;
}

function Dots({ id, path, lit }: { id: string; path: string; lit: boolean }) {
    const first = phase(id);
    return [first, first + 0.5].map((at, i) => (
        <circle key={i} className={styles.dot} data-lit={lit || undefined} r="4.5"
            style={{
                offsetPath: `path("${path}")`,
                animationDelay: `calc(${-at} * var(--time-flow))`,
            }} />
    ));
}

/** Of the lines through a door only those that reach it have a head. */
const hasHead = ({ kind, to }: Line) => kind === 'call' || kind === 'direct'
    || (kind === 'way' && to.startsWith('door:'));

function Way({ line, path, lit }: { line: Line; path: string; lit: boolean }) {
    const kind = line.kind === 'values' ? styles.values : `${styles.line} ${styles[line.state]}`;
    // What could be called directly is a lot, and would hide the rest.
    const quiet = line.kind === 'direct' && line.state !== 'live';
    return (
        <>
            <path className={`${kind} ${quiet ? styles.quiet : ''}`} d={path}
                data-lit={lit || undefined}
                markerEnd={hasHead(line) ? `url(#map-${line.state})` : undefined} />
            {line.state === 'live' && line.kind !== 'values'
                && <Dots id={line.id} path={path} lit={lit} />}
        </>
    );
}

export const Lines = memo(function Lines({ model, placed, lit, width }: {
    model: MapModel; placed: Layout; lit: Lit | null; width: number;
}) {
    const { orchestrator: box, height, stems, lines } = placed;
    const drawn = [...model.lines].sort((a, b) => order(a) - order(b));
    return (
        <svg className={styles.lines} width={width} height={height} aria-hidden="true">
            <defs>{STATES.map(state => <Arrow key={state} id={`map-${state}`} state={state} />)}</defs>
            <rect className={styles.floor} {...box} rx="52" />
            {stems.map(({ workload, path }) => (
                <path key={`${workload} ${path}`} className={styles.stem} d={path}
                    data-lit={lit?.nodes.has(`workload:${workload}`) || undefined} />
            ))}
            {drawn.map(line => (
                <Way key={line.id} line={line} path={lines[line.id]!.path}
                    lit={lit?.lines.has(line.id) ?? false} />
            ))}
        </svg>
    );
});
