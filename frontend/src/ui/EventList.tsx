import styles from './EventList.module.css';
import { useSettled } from './motion';

export interface EventListProps {
    /** Oldest first; `seq` tells a new event from one drawn again. */
    events: { seq: number; time: string; text: string }[];
    visible?: number;
}

export function EventList({ events, visible = 5 }: EventListProps) {
    const settled = useSettled();
    return (
        <ul className={styles.events} data-settled={settled || undefined}
            style={{ height: visible * 40 }}>
            {/* One more than shows, so that it is pushed out and does not vanish. */}
            {/* Newest first, as they are seen and read. */}
            {events.slice(-(visible + 1)).reverse().map((event, i) => (
                <li key={event.seq} aria-hidden={i >= visible || undefined}>
                    <div>
                        <time>{event.time}</time>
                        <span>{event.text}</span>
                    </div>
                </li>
            ))}
        </ul>
    );
}
