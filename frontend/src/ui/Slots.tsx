import { Digits } from './Digits';
import { useSettled } from './motion';
import styles from './Slots.module.css';

/** More than these are not told apart by eye: one bar fills in their place. */
const COUNTED = 32;

export function Slots({ used, total }: { used: number; total: number }) {
    const settled = useSettled();
    return (
        <div data-settled={settled || undefined} className={styles.slots}>
            {total <= COUNTED ? (
                <div className={styles.marks} aria-hidden="true">
                    {Array.from({ length: total }, (_, i) => (
                        <span key={i} className={i < used ? styles.used : undefined} />
                    ))}
                </div>
            ) : (
                <svg className={styles.bar} viewBox="0 0 100 6" preserveAspectRatio="none"
                    aria-hidden="true">
                    <rect width={Math.min(100, (used / total) * 100)} height="6" />
                </svg>
            )}
            <div><Digits value={used} /> of {total} in use</div>
        </div>
    );
}
