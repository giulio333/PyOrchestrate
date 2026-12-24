import { type ReactNode, useId } from 'react';
import styles from './Field.module.css';

/** What a Field would hold and nobody can change here: a text, in the same place. */
export function Fact({ label, hint, children }: {
    label: string; hint?: string; children: ReactNode;
}) {
    const id = useId();
    return (
        <div className={`${styles.field} ${styles.fact}`} role="group" aria-labelledby={id}>
            <span className={styles.label} id={id}>{label}</span>
            <span className={styles.box}>{children}</span>
            <span className={styles.hint}>{hint}</span>
        </div>
    );
}
