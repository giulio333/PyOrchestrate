import { time } from '../ui/format';
import styles from './Timeline.module.css';

/** Where the history begins, once events have been dropped from it. */
/** Where the history begins, null when there is nothing to say of it. */
export function HistoryStart({ since, now }: { since: number | null; now: number }) {
    if (since === null) return null;
    return <p className={styles.since}>History starts at {time(since, now)}</p>;
}
