import styles from './ProgressBar.module.css';
import { useSettled } from './motion';

/** How far something got, from 0 to 100. */
export function ProgressBar({ value }: { value: number }) {
    const settled = useSettled();
    return (
        <svg className={styles.bar} data-settled={settled || undefined} width="100%"
            height="8" role="progressbar" aria-label="Progress" aria-valuemin={0}
            aria-valuemax={100} aria-valuenow={value}>
            <rect className={styles.track} width="100%" height="8" rx="4" />
            <rect className={styles.value} width={`${value}%`} height="8" rx="4" />
        </svg>
    );
}
