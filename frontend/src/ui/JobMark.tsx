import styles from './JobMark.module.css';
import { useSettled } from './motion';

const SIGNS = {
    done: 'M11 17.5l4 4 8-8.5',
    failed: 'M12.5 12.5l9 9M21.5 12.5l-9 9',
    running: 'M11 17h.01M17 17h.01M23 17h.01',
    waiting: 'M11 17h.01M17 17h.01M23 17h.01',
    stopped: 'M12 17h10',
    idle: 'M14.5 12.5v9l7-4.5z',
};

export function JobMark({ state }: { state: keyof typeof SIGNS }) {
    const settled = useSettled();
    return (
        <svg className={`${styles.disc} ${state === 'failed' ? styles.failed : ''}`}
            data-settled={settled || undefined}
            width="34" height="34" viewBox="0 0 34 34" role="img" aria-label={state}>
            <circle cx="17" cy="17" r="15" />
            <path d={SIGNS[state]} />
        </svg>
    );
}
