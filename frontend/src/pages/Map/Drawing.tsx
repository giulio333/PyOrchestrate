// The map as a drawing, as wide as the window lets it be.
import { type ReactNode, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import type { EngineState } from '../../api/state';
import { useKeptRange } from '../runsOfEngine';
import { layout, type Layout } from './layout';
import { lit as litBy } from './lighting';
import { Lines } from './Lines';
import styles from './Map.module.css';
import type { MapModel, NodeId } from './model';
import { Leaving, PartNode } from './Nodes';
import { partsOf, type Told } from './parts';
import { sentence } from './sentences';
import { useLeaving } from './useLeaving';
import { useMeasure } from './useMeasure';

const MOST = 1660;
const SIDE = 40;

function watchWidth(changed: () => void) {
    const observer = new ResizeObserver(changed);
    observer.observe(document.documentElement);
    return () => observer.disconnect();
}

/** Without the scrollbar, which `100vw` would count. */
const useWidth = () => Math.min(MOST, useSyncExternalStore(
    watchWidth, () => document.documentElement.clientWidth) - 2 * SIDE);

/** The part to follow: the one under the pointer, or with the focus, or a client held. */
function usePointed(boxes: Layout['boxes']) {
    const [pointed, setPointed] = useState<Record<'pointer' | 'focus', NodeId | null>>(
        { pointer: null, focus: null });
    const [kept, setKept] = useState<NodeId | null>(null);
    useEffect(() => {
        const release = ({ key }: KeyboardEvent) => {
            if (key !== 'Escape') return;
            setKept(null);
            setPointed({ pointer: null, focus: null });
        };
        addEventListener('keydown', release);
        return () => removeEventListener('keydown', release);
    }, []);
    // One that has gone would leave the rest dark.
    const there = (id: NodeId | null) => (id !== null && boxes[id] ? id : null);
    return {
        active: there(pointed.pointer) ?? there(pointed.focus) ?? there(kept),
        kept,
        point: (id: NodeId | null, how: 'pointer' | 'focus') =>
            setPointed(old => ({ ...old, [how]: id })),
        keep: (id: NodeId) => setKept(old => (old === id ? null : id)),
    };
}

const MOST_NAMED = 2;

/** The capabilities on the lines that are lit. */
function Labels({ model, placed, lines, direct }: {
    model: MapModel; placed: Layout; lines: ReadonlySet<string>; direct: boolean;
}) {
    return model.lines
        .filter(line => lines.has(line.id) && line.capabilities.length > 0
            // Of an agent its own calls matter: that anyone may call it is said below.
            && (line.kind === 'call' || (line.kind === 'direct' && direct)))
        .map(({ id, capabilities }) => {
            const { x, y } = placed.lines[id]!.label;
            const others = capabilities.length - MOST_NAMED;
            return (
                <span key={id} className={styles.capability} style={{ left: x, top: y }}
                    aria-hidden="true">
                    {capabilities.slice(0, MOST_NAMED).join(', ')}{others > 0 && ` +${others}`}
                </span>
            );
        });
}

export function Drawing({ model, slots, older, ...told }: Told & {
    model: MapModel;
    slots: EngineState['slots'];
    /** The link to the Jobs that are not drawn. */
    older: ReactNode;
}) {
    const width = useWidth();
    const measure = useMeasure();
    const placed = useMemo(() => layout(model, width, measure), [model, width, measure]);
    const { active, kept, point, keep } = usePointed(placed.boxes);
    const lit = useMemo(() => (active === null ? null : litBy(model, active)), [model, active]);
    const { connections, workloads, runs, now: at } = told;
    const parts = useMemo(
        () => partsOf(model, placed, { connections, workloads, runs, now: at }),
        [model, placed, connections, workloads, runs, at]);
    const leaving = useLeaving(parts);
    const address = useKeptRange();
    const says = useMemo(
        () => (id: NodeId | null) => sentence(id, model, connections, connections.now),
        [model, connections]);
    const now = says(active);
    return (
        <>
            <section className={styles.map} data-lit={lit ? true : undefined}
                aria-label="Connections" style={{ width, height: placed.height }}>
                <Lines model={model} placed={placed} lit={lit} width={width} />
                <div className={styles.name} style={{ left: placed.orchestrator.x + 60 }}>
                    Orchestrator
                </div>
                <div className={styles.slots}>{slots.used} of {slots.total} slots in use</div>
                {placed.columns.map(({ title, x }) => (
                    <div key={title} className={styles.column} style={{ left: x }}>{title}</div>
                ))}
                {parts.map(part => (
                    <PartNode key={part.id} part={part} says={says(part.id)}
                        lit={lit?.nodes.has(part.id) ?? false} kept={kept === part.id}
                        onPoint={point} onKeep={keep} address={address} />
                ))}
                {leaving.map(part => <Leaving key={part.id} part={part} />)}
                {lit && (
                    <Labels model={model} placed={placed} lines={lit.lines}
                        direct={!active!.startsWith('workload:') && !active!.startsWith('service:')} />
                )}
                {placed.older && (
                    <div className={styles.older} style={{ left: placed.older.x, top: placed.older.y }}>
                        {older}
                    </div>
                )}
            </section>
            {/* Already the description of the part: it is not announced again. */}
            <div className={styles.says} data-testid="sentence">
                <p className={styles.title}>{now.title}</p>
                <p className={styles.detail}>{now.more}</p>
            </div>
        </>
    );
}
