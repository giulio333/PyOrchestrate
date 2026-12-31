import type { ReactNode } from 'react';
import { Chevron } from './Chevron';
import styles from './Summary.module.css';

/** What a `<details>` shows when it is closed, with the chevron of whatever opens. */
export function Summary({ name, children }: {
    /** The accessible name, when the words alone do not tell it from others. */
    name?: string;
    children: ReactNode;
}) {
    return (
        <summary className={styles.summary} aria-label={name}>{children}<Chevron /></summary>
    );
}
