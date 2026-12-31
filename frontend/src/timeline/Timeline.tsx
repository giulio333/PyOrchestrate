import type { Workload } from '../api/types';
import { Axis } from './Axis';
import { HistoryStart } from './HistoryStart';
import type { KeptGroup } from './linger';
import { Note } from './Note';
import { runKind } from './runs';
import styles from './Timeline.module.css';
import { TimelineRow, type RowProps } from './TimelineRow';
import { type Drawn, lastWords, useTimeline } from './useTimeline';

interface TimelineProps extends Drawn {
    workloads: Workload[];
    /** Written over the lines in place of the names of the groups. */
    title?: string;
}

type Times = Pick<RowProps, 't0' | 'now' | 'range' | 'onRead'>;

function TimelineGroup({ group, title, workload, times }: {
    group: KeptGroup; title?: string; workload: Workload | undefined; times: Times;
}) {
    const leaving = group.until !== null;
    return (
        <div className={`${styles.group} ${leaving ? styles.leaving : ''}`} inert={leaving}
            data-group>
            <div className={styles.name}>
                <span className={styles.title}>{title ?? group.name}</span>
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

/** The runs of a workload on its page, a line for each replica. */
export function Timeline({ title, workloads, ...drawn }: TimelineProps) {
    const { kept, times, sliding, cut, section } = useTimeline(drawn);
    const { clock, range, onRead } = drawn;
    const byName = new Map(workloads.map(workload => [workload.name, workload]));
    return (<>
        <section className={styles.timeline} {...section}>
            {kept.map(group => (
                <TimelineGroup key={group.name} group={group} title={title}
                    workload={byName.get(group.name)} times={{ ...times, onRead }} />
            ))}
            {/* An axis alone looks like something broken. */}
            {!kept.length && cut === null && (
                <p className={styles.empty}>Nothing ran in the last {lastWords(range)}</p>
            )}
            <Axis {...times} sliding={sliding} />
        </section>
        <HistoryStart since={cut} now={clock.engine} />
    </>);
}
