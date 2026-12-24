import type { ReactNode } from 'react';
import styles from './Field.module.css';

/** What a Field would hold and nobody can change here: a text, in the same place. */
export function Fact({ label, hint, children }: {
    label: string; hint?: string; children: ReactNode;
}) {
    return (
        <div className={styles.field} role="group">
            <span className={styles.label}>{label}</span>
            <span className={styles.box}>{children}</span>
            <span className={styles.hint}>{hint}</span>
        </div>
    );
}
