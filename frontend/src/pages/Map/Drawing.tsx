// The map as a drawing, as wide as the window lets it be.
import {
    type ReactNode, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore,
} from 'react';
import type { EngineState } from '../../api/state';
import type { ClassesAnswer } from '../../api/types';
import { useKeptRange } from '../runsOfEngine';
import { Card } from './Card';
import { labelsOf } from './labels';
import { layout, type Layout } from './layout';
import { Mark } from './Legend';
import { type Lit, lit as litBy } from './lighting';
import { Lines } from './Lines';
import styles from './Map.module.css';
import type { MapModel, NodeId } from './model';
import { AloneTitle } from './List';
import { type How, Leaving, PartNode } from './Nodes';
import { type Part, partsOf, type Told } from './parts';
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

interface Pointed { pointer: NodeId | null; focus: NodeId | null; last: How }

/**
 * The part to follow: the one under the pointer or with the focus, whichever moved last,
 * or a client held.
 */
function usePointed(boxes: Layout['boxes']) {
    const [{ pointer, focus, last }, setPointed] = useState<Pointed>(
        { pointer: null, focus: null, last: 'pointer' });
    const [kept, setKept] = useState<NodeId | null>(null);
    // Where the pointer was: a page that scrolls under it brings a part there too.
    const at = useRef('');
    useEffect(() => {
        const release = ({ key }: KeyboardEvent) => {
            if (key !== 'Escape') return;
            setKept(null);
            setPointed(old => ({ ...old, pointer: null, focus: null }));
        };
        const moved = ({ clientX, clientY }: PointerEvent) => { at.current = `${clientX} ${clientY}`; };
        addEventListener('keydown', release);
        addEventListener('pointermove', moved);
        return () => {
            removeEventListener('keydown', release);
            removeEventListener('pointermove', moved);
        };
    }, []);
    const point = useCallback((id: NodeId | null, how: How, where?: string) => {
        const moved = id !== null && where !== at.current;
        setPointed(old => ({ ...old, [how]: id, last: moved ? how : old.last }));
    }, []);
    const keep = useCallback((id: NodeId) => setKept(old => (old === id ? null : id)), []);
    // One that has gone would leave the rest dark.
    const there = (id: NodeId | null) => (id !== null && boxes[id] ? id : null);
    const [first, second] = last === 'pointer' ? [pointer, focus] : [focus, pointer];
    return { active: there(first) ?? there(second) ?? there(kept), kept, point, keep };
}

const MOST_NAMED = 2;

function Labels({ model, placed, lit, open }: {
    model: MapModel; placed: Layout; lit: Lit | null; open: boolean;
}) {
    return labelsOf(model, placed, lit, open).map(({ id, x, y, marks, capabilities, isLit }) => {
        const others = capabilities.length - MOST_NAMED;
        return (
            <span key={id} className={styles.label} style={{ left: x, top: y }}
                data-lit={isLit || undefined} aria-hidden="true">
                {marks.map(mark => <Mark key={mark.kind} {...mark} />)}
                {capabilities.length > 0 && (
                    <span className={styles.capability}>
                        {capabilities.slice(0, MOST_NAMED).join(', ')}
                        {others > 0 && ` +${others}`}
                    </span>
                )}
            </span>
        );
    });
}

export function Drawing({ model, slots, older, classes, ...told }: Told & {
    model: MapModel;
    classes: ClassesAnswer | undefined;
    slots: EngineState['slots'];
    /** The link to the Jobs that are not drawn. */
    older: ReactNode;
}) {
    const width = useWidth();
    const measure = useMeasure();
    const placed = useMemo(() => layout(model, width, measure), [model, width, measure]);
    const { active, kept, point, keep } = usePointed(placed.boxes);
    const lit = useMemo(() => (active === null ? null : litBy(model, active)), [model, active]);
    const { connections, workloads, runs, failures, now: at } = told;
    const parts = useMemo(
        () => partsOf(model, placed, { connections, workloads, runs, failures, now: at }),
        [model, placed, connections, workloads, runs, failures, at]);
    const leaving = useLeaving(parts);
    const carded = parts.find(part => part.id === active && part.offers?.length);
    const address = useKeptRange();
    const says = useMemo(() => new Map(parts.map(({ id }) =>
        [id, sentence(id, model, connections, connections.now)])), [parts, model, connections]);
    const now = (active !== null && says.get(active))
        || sentence(null, model, connections, connections.now);
    const drawn = (where: Part['where']) => parts.filter(part => part.where === where).map(part => (
        <PartNode key={part.id} part={part} says={says.get(part.id)!}
            href={part.kind === 'workload' ? address(part.href!) : part.href}
            lit={lit?.nodes.has(part.id) ?? false} kept={kept === part.id}
            onPoint={point} onKeep={keep} />
    ));
    // Wider than the page around it, in the middle of the window.
    const wide = { width, marginLeft: `calc(50% - ${width / 2}px)` };
    return (
        <>
            <section className={styles.map} data-lit={lit ? true : undefined}
                aria-label="Connections" style={{ ...wide, height: placed.height }}>
                <Lines model={model} placed={placed} lit={lit} width={width} />
                <div className={styles.name} style={{ left: placed.orchestrator.x + 60 }}>
                    Orchestrator
                </div>
                <div className={styles.slots}>{slots.used} of {slots.total} slots in use</div>
                {placed.columns.map(({ title, x }) => (
                    <div key={title} className={styles.column} style={{ left: x }}>{title}</div>
                ))}
                {drawn(undefined)}
                {placed.list && (
                    <div className={styles.alone} style={{ left: placed.list.x, top: placed.list.y }}>
                        <AloneTitle count={placed.list.count} />
                    </div>
                )}
                {drawn('list')}
                {placed.older && (
                    <div className={styles.older} style={{ left: placed.older.x, top: placed.older.y }}>
                        {older}
                    </div>
                )}
                {drawn('below')}
                {leaving.map(part => <Leaving key={part.id} part={part} />)}
                <Labels model={model} placed={placed} lit={lit}
                    open={!active?.startsWith('workload:') && !active?.startsWith('service:')} />
                {carded && (
                    <Card key={carded.id} part={carded} connections={connections} classes={classes}
                        width={width}
                        height={placed.height} onPoint={point} />
                )}
            </section>
            {/* Already the description of the part: it is not announced again. */}
            <div className={styles.bar} style={wide}>
                <div className={styles.says} data-testid="sentence">
                    <p className={styles.title}>{now.title}</p>
                    <p className={styles.detail}>{now.more}</p>
                </div>
            </div>
        </>
    );
}
