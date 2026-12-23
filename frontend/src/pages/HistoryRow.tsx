// One event: a line, and under it all that was recorded once it is opened.
import { memo, useRef } from 'react';
import type { HistoryEvent } from '../api/types';
import { Button } from '../ui/Button';
import { Chip } from '../ui/Chip';
import { Cross } from '../ui/Cross';
import { event as sentenceOf, time } from '../ui/format';
import hidden from '../ui/hidden.module.css';
import { useNeighbourAfter } from './focus';
import styles from './History.module.css';

interface DetailsProps {
    event: HistoryEvent;
    /** `seq` is of the event it was asked from. */
    onOnly: (agent: string, seq: number) => void;
}

function Details({ event, onOnly }: DetailsProps) {
    const data = Object.entries(event.data);
    const { agent, category, seq } = event;
    // First the whole name, which the row may cut.
    const fields = agent === null ? data : [['agent', agent] as const, ...data];
    return (
        <div className={styles.details}>
            {fields.length > 0 && (
                <dl>
                    {fields.map(([key, value], place) => (
                        // What was recorded may have an `agent` of its own.
                        <div key={`${place} ${key}`}>
                            <dt>{key}</dt>
                            <dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
                        </div>
                    ))}
                </dl>
            )}
            {!data.length && <p>Nothing else was recorded</p>}
            {category && <p>Category: {category}</p>}
            {agent !== null && <Button onClick={() => onOnly(agent, seq)}>Only this agent</Button>}
        </div>
    );
}

export interface HistoryRowProps extends DetailsProps {
    /** A time of today, to write the date of the other days. */
    today: number;
    open: boolean;
    /** It arrived while the list was on screen, and may move as it enters. */
    entering: boolean;
    onToggle: (seq: number, row: Element) => void;
}

export const HistoryRow = memo(function HistoryRow(props: HistoryRowProps) {
    const { event, today, open, entering, onToggle, onOnly } = props;
    // An old heartbeat is forgotten, also with the focus on it.
    const item = useRef<HTMLLIElement>(null);
    useNeighbourAfter(item);
    const at = time(event.t_wall, today, true);
    const sentence = sentenceOf(event);
    const title = [at, event.agent, sentence, event.event_name].filter(Boolean).join(' · ');
    const classes = `${open ? styles.open : ''} ${entering ? styles.entering : ''}`;
    return (
        <li ref={item} data-seq={event.seq} className={classes}>
            <button type="button" className={styles.row} aria-expanded={open} title={title}
                onClick={click => onToggle(event.seq, click.currentTarget)}>
                <time>{at}</time>
                <span className={styles.agent}>{event.agent}</span>
                <span className={styles.sentence}>{sentence}</span>
                <span className={styles.kind}>
                    {event.severity === 'ERROR' && (
                        <><Cross /><span className={hidden.hidden}>Error</span></>
                    )}
                    <Chip>{event.event_name}</Chip>
                </span>
            </button>
            {open && <Details event={event} onOnly={onOnly} />}
        </li>
    );
});
