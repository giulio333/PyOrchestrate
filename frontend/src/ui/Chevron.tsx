import styles from './Chevron.module.css';

/** The sign of something that opens: `chevron-right` of Lucide. */
export function Chevron() {
    return (
        <svg className={styles.chevron} width="16" height="16" viewBox="0 0 24 24"
            aria-hidden="true" data-chevron>
            <path d="m9 18 6-6-6-6" />
        </svg>
    );
}
