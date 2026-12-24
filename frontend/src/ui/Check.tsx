import { type ReactNode, useId } from 'react';
import styles from './Check.module.css';
import { naming, Problem } from './Labelled';

export interface CheckProps {
    /** What is on when it is checked. */
    children: ReactNode;
    checked: boolean;
    onChange: (checked: boolean) => void;
    onLeave?: () => void;
    /** Why it was not taken as it is. */
    error?: string;
    disabled?: boolean;
}

export function Check({ children, checked, onChange, onLeave, error, disabled }: CheckProps) {
    const id = useId();
    return (
        <span className={styles.box}>
            <label className={styles.check}>
                <input {...naming(id, { error })} type="checkbox" checked={checked}
                    disabled={disabled} onBlur={onLeave}
                    onChange={event => onChange(event.target.checked)} />
                <span>{children}</span>
            </label>
            {error && <Problem id={id}>{error}</Problem>}
        </span>
    );
}
