// One row: a line, and under it what it is made of once it is opened.
import { memo, useRef } from 'react';
import type { HistoryEvent } from '../api/types';
import { Chevron } from '../ui/Chevron';
import { Chip } from '../ui/Chip';
import { Cross } from '../ui/Cross';
import { clock } from '../ui/format';
import hidden from '../ui/hidden.module.css';
import { useNeighbourAfter } from './focus';
import { hasFailed, type Row } from './happened';
import styles from './History.module.css';
import { Details } from './HistoryDetails';

/** What is open: a row, and the event of it whose data shows. Both by `seq`. */
export interface Open {
    row: number;
    event: number | null;
}

/** The place of a row and of an event in it, for whoever has to find them. */
export const rowAt = (seq: number) => `[data-seq="${seq}"]`;
export const partAt = (seq: number) => `[data-part="${seq}"]`;

const Failed = () => <><Cross /><span className={hidden.hidden}>Error</span></>;

/** Word by word: the agent, the sentence if there is one, the internal name. */
function Recorded({ event, sentence }: { event: HistoryEvent; sentence: string | null }) {
    return (
        <>
            <span className={styles.agent}>{event.agent}</span>
            <span className={styles.sentence}>{sentence}</span>
            <span className={styles.kind}>
                {event.severity === 'ERROR' && <Failed />}
                <Chip>{event.event_name}</Chip>
            </span>
        </>
    );
}

export interface HistoryRowProps {
    /** The first event of the row, how many it has and what they say: the rest only when open. */
    first: HistoryEvent;
    /** The time of the row. */
    at: number;
    count: number;
    /** Null for an event no sentence is written for. */
    sentence: string | null;
    /** As it was recorded, and not as what happened. */
    all: boolean;
    opened: { row: Row; event: number | null } | null;
    /** It arrived while the list was on screen, and may move as it enters. */
    entering: boolean;
    /** `at` is what was pressed, and `next` what is open after it. */
    onOpen: (next: Open | null, at: string, pressed: Element) => void;
    onOnly: (event: HistoryEvent) => void;
}

export const HistoryRow = memo(function HistoryRow(props: HistoryRowProps) {
    const { first, at, count, sentence, all, opened, entering, onOpen, onOnly } = props;
    const { seq } = first;
    // An old heartbeat is forgotten, also with the focus on it.
    const item = useRef<HTMLLIElement>(null);
    useNeighbourAfter(item, 'li[data-seq]');
    const title = [clock(at, true), all && first.agent, sentence, all && first.event_name]
        .filter(Boolean).join(' · ');
    const classes = [
        all ? styles.recorded : styles.told, sentence === null && styles.brief,
        opened && styles.open, entering && styles.entering,
    ].filter(Boolean).join(' ');
    const next = opened ? null : { row: seq, event: count === 1 ? seq : null };
    return (
        <li ref={item} data-seq={seq} className={classes}>
            <button type="button" className={styles.row} aria-expanded={opened !== null}
                title={title} onClick={click => onOpen(next, rowAt(seq), click.currentTarget)}>
                <time>{clock(at, all)}</time>
                {all ? <Recorded event={first} sentence={sentence} /> : (
                    <>
                        {hasFailed(first) && <Cross />}
                        <span className={styles.sentence}>{sentence}</span>
                        {count > 1 && <Chevron />}
                    </>
                )}
            </button>
            {opened && (
                <Details row={opened.row} event={opened.event} all={all} onOnly={onOnly}
                    onEvent={(event, pressed, button) =>
                        onOpen({ row: seq, event }, partAt(pressed), button)} />
            )}
        </li>
    );
});
