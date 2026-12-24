// The lines, the oldest first, and what stands among them.
import { memo, type RefObject, useMemo } from 'react';
import type { LogFilters, LogsState } from '../../api/logs';
import type { LogLine } from '../../api/types';
import { AgentName } from '../../ui/AgentName';
import { clock } from '../../ui/format';
import styles from './Logs.module.css';
import { gapWords, isError, isWarning, type Row, topWords, withDays } from './words';

function toneOf(line: LogLine) {
    if (isError(line)) return styles.error;
    return isWarning(line) ? styles.warning : undefined;
}

const Line = memo(function Line({ line }: { line: LogLine }) {
    return (
        <li className={`${styles.line} ${toneOf(line) ?? ''}`}>
            <time>{clock(line.t, true)}</time>
            <span className={styles.level}>{line.level}</span>
            <span className={styles.agent}><AgentName name={line.agent} /></span>
            <div className={styles.said}>
                <p>{line.message}</p>
                {line.trace && <p className={styles.trace}>{line.trace}</p>}
                {line.cut && <p className={styles.soft}>Shortened. The log file has all of it</p>}
                {line.by_orchestrator && <p className={styles.soft}>Added by the orchestrator</p>}
            </div>
        </li>
    );
});

function RowOf({ row }: { row: Row }) {
    if (row.kind === 'line') return <Line line={row.line} />;
    return <li className={styles.note}>{row.kind === 'gap' ? gapWords(row) : row.text}</li>;
}

export function Lines({ box, state, filters, today, onScroll }: {
    box: RefObject<HTMLDivElement | null>;
    state: LogsState;
    filters: LogFilters;
    /** A time of today, to name the days. */
    today: number;
    onScroll: () => void;
}) {
    const rows = useMemo(() => withDays(state.items, today), [state.items, today]);
    return (
        // Hundreds of lines a second may come: none of them is announced.
        <div ref={box} className={styles.box} role="log" aria-live="off" aria-label="Lines"
            tabIndex={0} onScroll={onScroll}>
            <div>
                {topWords(state, filters).map(words => (
                    <p key={words} className={styles.note}>{words}</p>
                ))}
                <ol>{rows.map(row => <RowOf key={row.id} row={row} />)}</ol>
            </div>
        </div>
    );
}
