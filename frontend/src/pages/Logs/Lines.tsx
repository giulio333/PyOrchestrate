// The lines, the oldest first, and what stands among them.
import { type ClipboardEvent, memo, type RefObject, useMemo } from 'react';
import type { LogsState } from '../../api/logs';
import type { LogLine } from '../../api/types';
import { AgentName } from '../../ui/AgentName';
import { clock } from '../../ui/format';
import styles from './Logs.module.css';
import {
    copied, cutWords, gapWords, ofOneAgent, type Row, toneOf, topWords, withDays,
} from './words';

/** What is selected goes as whole lines, unless it is a part of one message. */
function copy(event: ClipboardEvent, rows: Row[]) {
    const selection = getSelection();
    const list = event.currentTarget.querySelector('ol')!;
    const { anchorNode, focusNode } = selection ?? {};
    const within = [...list.querySelectorAll(`.${styles.said}`)]
        .some(said => said.contains(anchorNode ?? null) && said.contains(focusNode ?? null));
    if (!selection || within) return;
    const chosen = rows.filter((_, at) => selection.containsNode(list.children[at]!, true));
    if (!chosen.length) return;
    event.preventDefault();
    event.clipboardData.setData('text/plain', chosen.map(copied).join('\n'));
}

const Line = memo(function Line({ line }: { line: LogLine }) {
    const cut = cutWords(line);
    return (
        <li className={`${styles.line} ${styles[toneOf(line)]}`}>
            <time>{clock(line.t, true)}</time>
            <span className={styles.level}><span>{line.level}</span></span>
            <span className={styles.agent}><AgentName name={line.agent} /></span>
            <div className={styles.said}>
                <p>{line.message}</p>
                {line.trace && <p className={styles.trace}>{line.trace}</p>}
                {cut && <p className={styles.soft}>{cut}</p>}
                {line.by_orchestrator && <p className={styles.soft}>Added by the orchestrator</p>}
            </div>
        </li>
    );
});

function RowOf({ row }: { row: Row }) {
    if (row.kind === 'line') return <Line line={row.line} />;
    return <li className={styles.note}>{row.kind === 'gap' ? gapWords(row) : row.text}</li>;
}

export function Lines({ box, state, today, onScroll, onReach }: {
    box: RefObject<HTMLDivElement | null>;
    state: LogsState;
    /** A time of today, to name the days. */
    today: number;
    onScroll: () => void;
    /** The wheel, a key or the pointer is used on the lines. */
    onReach: () => void;
}) {
    const rows = useMemo(() => withDays(state.items, today), [state.items, today]);
    return (
        // Hundreds of lines a second may come: none of them is announced.
        <div ref={box} className={styles.box} role="log" aria-live="off" aria-label="Lines"
            data-one-agent={ofOneAgent(state.items) || undefined}
            tabIndex={0} onScroll={onScroll} onCopy={event => copy(event, rows)}
            onWheel={onReach} onKeyDown={onReach} onPointerDown={onReach}>
            <div>
                {topWords(state).map(words => (
                    <p key={words} className={styles.note}>{words}</p>
                ))}
                <ol>{rows.map(row => <RowOf key={row.id} row={row} />)}</ol>
            </div>
        </div>
    );
}
