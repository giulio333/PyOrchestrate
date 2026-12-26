import { type ReactNode, useId } from 'react';
import styles from './Field.module.css';

/** What a Field would hold and nobody can change here: a text, in the same place. */
export function Fact({ label, name, hint, error, children }: {
    label: string;
    /** The accessible name, when the label alone does not tell it from others. */
    name?: string;
    hint?: ReactNode;
    /** A Problem, under it. */
    error?: ReactNode;
    children: ReactNode;
}) {
    const id = useId();
    return (
        <div className={`${styles.field} ${styles.fact}`} role="group" aria-label={name}
            aria-labelledby={name ? undefined : id}>
            <span className={styles.label} id={id}>{label}</span>
            <span className={styles.box}>{children}</span>
            <span className={styles.hint}>{hint}</span>
            {error}
        </div>
    );
}
