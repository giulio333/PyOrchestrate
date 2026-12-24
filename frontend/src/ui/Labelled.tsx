import type { ReactNode } from 'react';
import { Cross } from './Cross';
import styles from './Field.module.css';
import hidden from './hidden.module.css';

/** What Field and Select have in common. */
export interface LabelledProps {
    label: string;
    /** The accessible name, when the label alone does not tell it from others. */
    name?: string;
    /** Where the value comes from, or what it was. */
    hint?: string;
    /** No room is left for a hint, and on a narrow page the label stays beside the field. */
    bare?: boolean;
    /** The label is only heard: what the control shows says what it is. */
    unlabelled?: boolean;
    error?: string;
    disabled?: boolean;
}

/** What the control needs to be read with its label, its hint and its error. */
export function naming(id: string, { name, hint, error }: Partial<LabelledProps>) {
    return {
        id,
        'aria-label': name,
        'aria-invalid': error ? true : undefined,
        'aria-describedby':
            [hint && `${id}hint`, error && `${id}error`].filter(Boolean).join(' ') || undefined,
    };
}

/** Why the value of the control `id` is not taken; `quiet` when it is announced elsewhere. */
export function Problem({ id, quiet, children }: {
    id: string; quiet?: boolean; children: ReactNode;
}) {
    return (
        <div className={styles.error} id={`${id}error`} role={quiet ? undefined : 'alert'}>
            <Cross /><span>{children}</span>
        </div>
    );
}

/** A label, room for the control, and what is said beside it and under it. */
export function Labelled({ id, label, hint, error, bare, unlabelled, children }:
    LabelledProps & { id: string; children: ReactNode }) {
    return (
        <div className={`${styles.field} ${bare ? styles.bare : ''}`}>
            <label htmlFor={id} className={unlabelled ? hidden.hidden : undefined}>{label}</label>
            <div className={styles.box}>{children}</div>
            {!bare && !unlabelled && <span className={styles.hint} id={`${id}hint`}>{hint}</span>}
            {error && <Problem id={id}>{error}</Problem>}
        </div>
    );
}
