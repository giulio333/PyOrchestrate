import { type KeyboardEvent, useState } from 'react';
import { Cross } from '../ui/Cross';
import styles from './Timeline.module.css';
import type { KeptRow } from './linger';
import { runName } from './runName';
import { retries, type Run, type runKind } from './runs';
import { percent } from './scale';

export interface RowProps {
    row: KeptRow;
    group: { name: string; isJob: boolean };
    kindOf: (run: Run) => ReturnType<typeof runKind>;
    t0: number;
    range: number;
    now: number;
    onRead: (run: Run | null) => void;
}

/** Where a time falls; what is far older than the range is cut short. */
const place = (t: number, { t0, range }: RowProps) => Math.max(-100, percent(t, t0, range));

/** A run still open reaches a whole range past the edge, where it is clipped. */
function span(run: Run, props: RowProps) {
    const from = run.from === null ? -100 : place(run.from, props);
    const to = run.to === null ? 200 : place(run.to, props);
    return { left: `${from}%`, width: `${Math.max(0, to - from)}%` };
}

/** The arrows walk the runs of a row, which is a single stop of Tab. */
function walk(event: KeyboardEvent<HTMLButtonElement>) {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const runs = [...event.currentTarget.parentElement!.querySelectorAll('button')];
    runs[runs.indexOf(event.currentTarget) + step]?.focus();
}

function Lines(props: RowProps) {
    const { row, group, onRead } = props;
    const [focused, setFocused] = useState<string | null>(null);
    const last = row.runs.at(-1)!;
    const stop = row.runs.some(run => run.id === focused) ? focused : last.id;
    return (
        <div className={styles.track}>
            {row.runs.map((run, i) => {
                const next = row.runs[i + 1];
                if (run.outcome !== 'failed' || !next || next.from === null) return null;
                if (!retries(run, next)) return null;
                const from = place(run.to!, props);
                const width = `${Math.max(0, place(next.from, props) - from)}%`;
                return <div key={`w${run.id}`} className={styles.wait}
                    style={{ left: `${from}%`, width }} />;
            })}
            {row.runs.map(run => (
                <button key={run.id} type="button" style={span(run, props)}
                    className={`${styles.run} ${styles[props.kindOf(run)]}`}
                    data-outcome={run.outcome ?? undefined}
                    data-cut={place(run.from ?? 0, props) < 0 || undefined}
                    aria-label={runName(run, group.name, group.isJob, props.now)}
                    tabIndex={run.id === stop ? 0 : -1} onKeyDown={walk}
                    onFocus={() => { setFocused(run.id); onRead(run); }}
                    onBlur={event => {
                        const stays = event.currentTarget.parentElement!.contains(event.relatedTarget);
                        if (!stays) setFocused(null);
                    }}
                    onPointerEnter={() => onRead(run)} onClick={() => onRead(run)}>
                    <span className={styles.line} />
                </button>
            ))}
        </div>
    );
}

/** The crosses and the dots at the ends, outside the clip of the lines. */
function Ends(props: RowProps) {
    return (
        <div className={styles.ends} aria-hidden="true">
            <div className={styles.track}>
                {props.row.runs.map(run => {
                    if (run.outcome !== 'failed' && run.outcome !== 'done') return null;
                    return (
                        <div key={run.id} className={`${styles.end} ${styles[run.outcome]}`}
                            style={{ left: `${place(run.to!, props)}%` }}>
                            {run.outcome === 'failed' && <Cross />}
                        </div>
                    );
                })}
            </div>
        </div>
    );
}

export function TimelineRow(props: RowProps) {
    const leaving = props.row.until !== null;
    const last = props.row.runs.at(-1)!;
    const on = !leaving && last.to === null;
    return (
        <div className={`${styles.row} ${leaving ? styles.leaving : ''}`} inert={leaving}
            data-row={`${props.row.place}:${props.group.name}`}>
            <div className={styles.clip}><Lines {...props} /></div>
            <Ends {...props} />
            <div aria-hidden="true"
                className={`${styles.dot} ${styles[props.kindOf(last)]} ${on ? styles.on : ''}`} />
        </div>
    );
}
