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

interface JobMarkProps {
    state: keyof typeof SIGNS;
    /** From 0 to 100: a ring that fills takes the place of the disc and its sign. */
    progress?: number;
}

export function JobMark({ state, progress }: JobMarkProps) {
    const settled = useSettled();
    if (progress !== undefined) {
        return (
            <svg className={styles.ring} data-settled={settled || undefined}
                width="34" height="34" viewBox="0 0 34 34" role="img" aria-label={state}>
                <circle cx="17" cy="17" r="13.5" />
                {/* A dash of no length would still draw its round ends. */}
                {progress > 0 && (
                    <circle className={styles.filled} cx="17" cy="17" r="13.5" pathLength="100"
                        strokeDasharray={`${progress} 100`} transform="rotate(-90 17 17)" />
                )}
            </svg>
        );
    }
    return (
        <svg className={`${styles.disc} ${state === 'failed' ? styles.failed : ''}`}
            data-settled={settled || undefined}
            width="34" height="34" viewBox="0 0 34 34" role="img" aria-label={state}>
            <circle cx="17" cy="17" r="15" />
            <path d={SIGNS[state]} />
        </svg>
    );
}
