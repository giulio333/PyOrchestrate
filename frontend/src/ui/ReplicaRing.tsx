import { useSettled } from './motion';
import styles from './ReplicaRing.module.css';

/** Where each segment starts, how long it is and whether it is lit, out of 100. */
function segments(desired: number, ready: number): [number, number, boolean][] {
    const count = Math.max(1, desired);
    // Too many to count: one arc for the share that is ready.
    if (count > 8) return [[0, 100, false], [0, (100 * Math.min(ready, count)) / count, true]];
    const length = count === 1 ? 100 : 100 / count - Math.min(7, 40 / count);
    return Array.from({ length: count }, (_, i) => [(i * 100) / count, length, i < ready]);
}

export function ReplicaRing({ desired, ready }: { desired: number; ready: number }) {
    const settled = useSettled();
    return (
        <svg className={styles.ring} data-settled={settled || undefined} width="34" height="34"
            viewBox="0 0 34 34" role="img" aria-label={`${ready} of ${desired} ready`}>
            {segments(desired, ready).map(([start, length, lit], i) => (
                <circle key={i} cx="17" cy="17" r="13" pathLength="100"
                    className={lit && length ? styles.ready : undefined}
                    strokeDasharray={`${length} ${100 - length}`} strokeDashoffset={-start} />
            ))}
        </svg>
    );
}
