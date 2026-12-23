import styles from './Chevron.module.css';

/** The sign of something that opens. */
export function Chevron() {
    return (
        <svg className={styles.chevron} width="16" height="16" viewBox="0 0 16 16"
            aria-hidden="true" data-chevron>
            <path d="M6 4l4 4M10 8l-4 4" />
        </svg>
    );
}
