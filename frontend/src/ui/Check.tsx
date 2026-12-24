import type { ReactNode } from 'react';
import styles from './Check.module.css';

export interface CheckProps {
    /** What is on when it is checked. */
    children: ReactNode;
    checked: boolean;
    onChange: (checked: boolean) => void;
    disabled?: boolean;
}

export function Check({ children, checked, onChange, disabled }: CheckProps) {
    return (
        <label className={styles.check}>
            <input type="checkbox" checked={checked} disabled={disabled}
                onChange={event => onChange(event.target.checked)} />
            <span>{children}</span>
        </label>
    );
}
