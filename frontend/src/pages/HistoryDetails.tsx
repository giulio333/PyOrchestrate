// What is under a row once it is opened: the data of its event, or its events.
import { Link } from 'react-router';
import type { HistoryEvent } from '../api/types';
import { Button } from '../ui/Button';
import { clock } from '../ui/format';
import { hasFailed, type Row } from './happened';
import styles from './History.module.css';
import { logsHref } from './Logs/filters';
import { isStart } from './replacements';

export interface RecordedProps {
    event: HistoryEvent;
    /** Among every event, where the agents are what is looked for. */
    all: boolean;
    onOnly: (event: HistoryEvent) => void;
}

/** All that was recorded of one event. */
function Recorded({ event, all, onOnly }: RecordedProps) {
    const data = Object.entries(event.data);
    const { agent, category } = event;
    // First the whole name, which the row may cut.
    const fields = agent === null ? data : [['agent', agent] as const, ...data];
    return (
        <div className={styles.details} data-recorded>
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
            {agent !== null && (
                <div className={styles.ways}>
                    <Button onClick={() => onOnly(event)}>
                        {all ? 'Only this agent' : 'Every event of this agent'}
                    </Button>
                    <Link to={logsHref({ agent })}>Logs of this agent</Link>
                </div>
            )}
        </div>
    );
}

interface DetailsProps extends Omit<RecordedProps, 'event'> {
    row: Row;
    /** The event whose data shows, by its `seq`. */
    event: number | null;
    /** `event` is null to close the one open. */
    onEvent: (event: number | null, seq: number, button: Element) => void;
}

/** One event shows its data at once; several are listed, each to be opened. */
export function Details({ row, event, onEvent, ...rest }: DetailsProps) {
    const { events } = row;
    const several = events.length > 1;
    // In a rollout, and among failures, the time and the agent do not say which happened.
    const both = events.some(isStart) && !events.every(isStart);
    // The same elements for one and for more, so that the data of the one is still
    // there, with its focus and its selection, when another joins it.
    return (
        // The oldest first: one that joins them pushes none away.
        <ol className={several ? styles.parts : styles.alone} role={several ? undefined : 'none'}>
            {events.map(item => {
                const open = !several || item.seq === event;
                return (
                    <li key={item.seq} data-part={item.seq} role={several ? undefined : 'none'}>
                        {several && (
                            <button type="button" aria-expanded={open}
                                title={item.agent ?? undefined}
                                onClick={click => onEvent(open ? null : item.seq, item.seq,
                                    click.currentTarget)}>
                                <time>{clock(item.t_wall, true)}</time>
                                {both && (
                                    <span className={styles.what}>
                                        {isStart(item) ? 'started'
                                            : hasFailed(item) ? 'failed' : 'stopped'}
                                    </span>
                                )}
                                <span>{item.agent}</span>
                            </button>
                        )}
                        {open && <Recorded event={item} {...rest} />}
                    </li>
                );
            })}
        </ol>
    );
}
