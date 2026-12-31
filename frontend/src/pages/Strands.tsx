// The runs of one workload on its row of the Overview: a line for each replica, close together.
import type { CSSProperties } from 'react';
import type { Workload } from '../api/types';
import type { KeptGroup } from '../timeline/linger';
import { runKind } from '../timeline/runs';
import { TimelineRow, type RowProps } from '../timeline/TimelineRow';
import times from '../timeline/Timeline.module.css';
import { pitchOf } from './sections';
import styles from './Board.module.css';

export type Times = Pick<RowProps, 't0' | 'now' | 'range' | 'onRead'>;

/** The sign of now, one for all the lines that reach it. */
function Now({ group, workload, pitch }: {
    group: KeptGroup; workload?: Workload; pitch: number;
}) {
    const rows = group.rows.filter(row => row.until === null);
    const open = rows.flatMap((row, at) => {
        const last = row.runs.at(-1)!;
        return last.to === null ? [{ at, kind: runKind(last, workload) }] : [];
    });
    const [first, last] = [open[0], open.at(-1)];
    if (!first || !last) return null;
    const kind = open.some(item => item.kind === 'current') ? 'current' : first.kind;
    return (
        <span aria-hidden="true" data-now={kind} className={`${styles.now} ${times[kind]}`} style={{
            top: first.at * pitch + pitch / 2 - 9, height: (last.at - first.at) * pitch + 18,
        }} />
    );
}

export function Strands({ group, workload, times: drawn }: {
    group: KeptGroup; workload?: Workload; times: Times;
}) {
    const rows = group.rows.filter(row => row.until === null);
    const pitch = pitchOf({ rows });
    return (
        <div className={`${times.group} ${times.dense} ${styles.strands}`}
            data-thin={rows.length > 8 || undefined}
            style={{ '--pitch': `${pitch}px` } as CSSProperties}>
            {group.rows.map(row => (
                <TimelineRow key={row.place} row={row} group={group}
                    kindOf={run => runKind(run, workload)} {...drawn} />
            ))}
            <Now group={group} workload={workload} pitch={pitch} />
        </div>
    );
}
