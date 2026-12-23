import styles from './Cross.module.css';

/** The sign of a failure; the words or the name beside it say the same. */
export function Cross() {
    return (
        <svg className={styles.cross} width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
            <path d="M2 2l8 8M10 2l-8 8" />
        </svg>
    );
}
