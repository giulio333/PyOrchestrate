import { useMemo } from 'react';
import type { HistoryEvent } from '../api/types';
import { EventList } from '../ui/EventList';
import { event, time } from '../ui/format';
import styles from './Overview.module.css';

const SHOWN = 5;

/** The last events that have a sentence, one more than shows, oldest first. */
function latest(events: HistoryEvent[], now: number) {
    const found: { seq: number; time: string; text: string }[] = [];
    for (let i = events.length - 1; i >= 0 && found.length <= SHOWN; i -= 1) {
        const item = events[i]!;
        const text = event(item);
        if (text !== null) found.push({ seq: item.seq, time: time(item.t_wall, now), text });
    }
    return found.reverse();
}

export function LatestEvents({ events, now, since }: {
    events: HistoryEvent[]; now: number;
    /** Not null once events have been dropped: then `No events yet` would be false. */
    since: number | null;
}) {
    // The clock of a later reading changes only how yesterday is written.
    const day = new Date(now * 1000).toDateString();
    const shown = useMemo(() => latest(events, now), [events, day]);
    return (
        <section className={styles.events}>
            <h2 className={styles.heading}>Latest events</h2>
            {shown.length > 0 && <EventList events={shown} visible={SHOWN} />}
            {!shown.length && since === null && <p className={styles.hint}>No events yet</p>}
        </section>
    );
}
