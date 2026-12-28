// The lines of the map, under its parts. What they say is said by the parts.
import { memo } from 'react';
import type { Layout } from './layout';
import { Arrow } from './Legend';
import type { Lit } from './lighting';
import styles from './Map.module.css';
import { isQuiet, type Line, type Look, lookOf, type MapModel } from './model';

/** What is going on is drawn over the rest. */
const OVER: Look[] = ['possible', 'called', 'refused', 'live', 'expected', 'failed'];
const order = (line: Line) => (line.kind === 'values' ? -1 : OVER.indexOf(lookOf(line)));

/** Where in its way a line starts: not all of them together. */
function phase(id: string): number {
    let sum = 0;
    for (const letter of id) sum = (sum * 31 + letter.charCodeAt(0)) % 997;
    return sum / 997;
}

function Dots({ id, path, look, lit }: {
    id: string; path: string; look: Look; lit: boolean;
}) {
    const first = phase(id);
    return [first, first + 0.5].map((at, i) => (
        <circle key={i} className={`${styles.dot} ${styles[`${look}Head`]}`}
            data-lit={lit || undefined} r="4.5" style={{
                offsetPath: `path("${path}")`,
                animationDelay: `calc(${-at} * var(--time-flow))`,
            }} />
    ));
}

/** Of the lines through a door only those that reach it have a head. */
const hasHead = ({ kind, to }: Line) => kind === 'call' || kind === 'open'
    || (kind === 'way' && to.startsWith('door:'));

function Way({ line, path, lit }: { line: Line; path: string; lit: boolean }) {
    const look = lookOf(line);
    const kind = line.kind === 'values' ? styles.values : `${styles.line} ${styles[look]}`;
    return (
        <>
            <path className={`${kind} ${isQuiet(line) ? styles.quiet : ''}`} d={path}
                data-lit={lit || undefined}
                markerEnd={hasHead(line) ? `url(#map-${look})` : undefined} />
            {line.state === 'live' && line.kind !== 'values'
                && <Dots id={line.id} path={path} look={look} lit={lit} />}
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
            <defs>{OVER.map(look => <Arrow key={look} id={`map-${look}`} look={look} />)}</defs>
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
