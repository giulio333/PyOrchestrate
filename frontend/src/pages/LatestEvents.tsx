import { useMemo, useState } from 'react';
import type { HistoryEvent } from '../api/types';
import { EventList } from '../ui/EventList';
import { time } from '../ui/format';
import { dated, nothing, rememberRows, sentence } from './happened';
import styles from './Overview.module.css';

const SHOWN = 5;

export function LatestEvents({ events, now, since }: {
    events: HistoryEvent[]; now: number;
    /** Not null once events have been dropped: then `No events yet` would be false. */
    since: number | null;
}) {
    // The clock of a later reading changes only how yesterday is written.
    const day = new Date(now * 1000).toDateString();
    const [rowsOf] = useState(rememberRows);
    const rows = useMemo(() => rowsOf(events), [events, rowsOf]);
    // One more than shows: it is the one pushed out.
    const shown = useMemo(() => rows.slice(-SHOWN - 1).map(row => (
        { seq: row.seq, time: time(dated(row).t_wall, now), text: sentence(row) }
    )), [rows, day]);
    return (
        <section className={styles.events}>
            <h2 className={styles.heading}>Latest events</h2>
            {shown.length ? <EventList events={shown} visible={SHOWN} />
                : <p className={styles.hint}>{nothing(since)}</p>}
        </section>
    );
}
