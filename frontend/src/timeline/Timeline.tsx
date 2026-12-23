import { useLayoutEffect, useRef } from 'react';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { useReducedMotion, useSettled } from '../ui/motion';
import { Axis } from './Axis';
import { useGlide } from './glide';
import { type KeptGroup, useLingering } from './linger';
import { type Group, type Run, runKind } from './runs';
import styles from './Timeline.module.css';
import { TimelineRow, type RowProps } from './TimelineRow';

export interface TimelineProps {
    groups: Group[];
    workloads: Workload[];
    clock: EngineState['clock'];
    /** Seconds shown, ending now. */
    range: number;
    /** False when the orchestrator does not answer: time stands still. */
    live: boolean;
    /** The run under the pointer or the focus, null when it leaves. */
    onRead(run: Run | null): void;
}

type Times = Pick<RowProps, 't0' | 'now' | 'range' | 'onRead'>;

function TimelineGroup({ group, workload, times }: {
    group: KeptGroup; workload: Workload | undefined; times: Times;
}) {
    const leaving = group.until !== null;
    return (
        <div className={`${styles.group} ${leaving ? styles.leaving : ''}`} inert={leaving}>
            <div className={styles.name}>
                <span className={styles.title}>{group.name}</span>
                {group.waiting > 0 && (
                    <span className={styles.soft}>{group.waiting} waiting for a slot</span>
                )}
            </div>
            {group.rows.map(row => (
                <TimelineRow key={row.place} row={row} group={group}
                    kindOf={run => runKind(run, workload)} {...times} />
            ))}
            {group.folded > 0 && <div className={styles.soft}>and {group.folded} more</div>}
        </div>
    );
}

/** Tell that nothing is read when the focused line leaves the page by itself. */
function useLostFocus(onRead: TimelineProps['onRead']) {
    const section = useRef<HTMLElement>(null);
    const focused = useRef<Element | null>(null);
    useLayoutEffect(() => {
        const line = focused.current;
        if (line && !line.isConnected) {
            focused.current = null;
            onRead(null);
        }
    });
    return { section, focused };
}

export function Timeline({ groups, workloads, clock, range, live, onRead }: TimelineProps) {
    const reduced = useReducedMotion();
    const settled = useSettled();
    const { section, focused } = useLostFocus(onRead);
    const { t0, now, sliding } = useGlide(
        section, { clock, range, moving: live && !reduced }, settled);
    const kept = useLingering(groups, { sliding, still: !settled });
    const byName = new Map(workloads.map(workload => [workload.name, workload]));
    return (
        <section ref={section} className={styles.timeline} aria-label="Runs over time"
            data-settled={settled || undefined} data-sliding={sliding || undefined}
            onPointerLeave={() => onRead(null)}
            onFocus={event => { focused.current = event.target; }}
            onBlur={event => {
                if (event.currentTarget.contains(event.relatedTarget)) return;
                focused.current = null;
                onRead(null);
            }}>
            {kept.map(group => (
                <TimelineGroup key={group.name} group={group} workload={byName.get(group.name)}
                    times={{ t0, now, range, onRead }} />
            ))}
            <Axis t0={t0} now={now} range={range} sliding={sliding} />
        </section>
    );
}
