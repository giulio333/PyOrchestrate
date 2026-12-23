import type { ReactNode } from 'react';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { useReducedMotion, useSettled } from '../ui/motion';
import { Axis } from './Axis';
import { useKeptFocus } from './focus';
import { useGlide } from './glide';
import { HistoryStart } from './HistoryStart';
import { type KeptGroup, useLingering } from './linger';
import { Note } from './Note';
import { type Group, type Run, runKind } from './runs';
import styles from './Timeline.module.css';
import { TimelineRow, type RowProps } from './TimelineRow';

export interface TimelineProps {
    groups: Group[];
    workloads: Workload[];
    clock: EngineState['clock'];
    /** Written over the lines in place of the names of the groups. */
    title?: string;
    /** The name of a group as a link, null when there is nothing to open. */
    link?: (name: string, className: string) => ReactNode;
    /** When the history begins, null or left out when none of it was dropped;
     * said, and nothing concluded from an empty range, when that is within it. */
    since?: number | null;
    /** Seconds shown, ending now. */
    range: number;
    /** False when the orchestrator does not answer: time stands still. */
    live: boolean;
    /** The run under the pointer or the focus, null when it leaves. */
    onRead(run: Run | null): void;
}

/** The range in words: `15 minutes`, `hour`, `6 hours`. */
function lastWords(seconds: number): string {
    if (seconds < 3600) return `${seconds / 60} minutes`;
    return seconds === 3600 ? 'hour' : `${seconds / 3600} hours`;
}

type Times = Pick<RowProps, 't0' | 'now' | 'range' | 'onRead'>;

function TimelineGroup({ group, title, link, workload, times }: {
    group: KeptGroup; title?: string; link: TimelineProps['link'];
    workload: Workload | undefined; times: Times;
}) {
    const leaving = group.until !== null;
    return (
        <div className={`${styles.group} ${leaving ? styles.leaving : ''}`} inert={leaving}
            data-group>
            <div className={styles.name}>
                {link?.(group.name, styles.title!)
                    ?? <span className={styles.title}>{title ?? group.name}</span>}
                <Note count={group.waiting} className={styles.waiting!}
                    words={count => `${count} waiting for a slot`} />
            </div>
            {group.rows.map(row => (
                <TimelineRow key={row.place} row={row} group={group}
                    kindOf={run => runKind(run, workload)} {...times} />
            ))}
            <Note count={group.folded} className={styles.more!}
                words={count => `and ${count} more`} />
        </div>
    );
}

export function Timeline(props: TimelineProps) {
    const { groups, title, link, since = null, workloads, clock, range, live, onRead } = props;
    const reduced = useReducedMotion();
    const settled = useSettled();
    const { section, focus, blur } = useKeptFocus(onRead);
    const { t0, now, sliding } = useGlide(
        section, { clock, range, moving: live && !reduced }, settled);
    const kept = useLingering(groups, { sliding, still: !settled });
    const byName = new Map(workloads.map(workload => [workload.name, workload]));
    // Dropped from within the range: nobody knows whether anything ran in it.
    const cut = since !== null && since > clock.engine - range;
    return (<>
        <section ref={section} className={styles.timeline} aria-label="Runs over time"
            data-settled={settled || undefined} data-sliding={sliding || undefined}
            onPointerLeave={() => onRead(null)}
            onFocus={event => focus(event.target)}
            onBlur={event => {
                if (!event.currentTarget.contains(event.relatedTarget)) blur();
            }}>
            {kept.map(group => (
                <TimelineGroup key={group.name} group={group} title={title} link={link}
                    workload={byName.get(group.name)}
                    times={{ t0, now, range, onRead }} />
            ))}
            {/* An axis alone looks like something broken. */}
            {!kept.length && !cut && (
                <p className={styles.empty}>Nothing ran in the last {lastWords(range)}</p>
            )}
            <Axis t0={t0} now={now} range={range} sliding={sliding} />
        </section>
        <HistoryStart since={cut ? since : null} now={clock.engine} />
    </>);
}
