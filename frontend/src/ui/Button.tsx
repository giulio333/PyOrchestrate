import type { ReactNode } from 'react';
import styles from './Button.module.css';

export interface ButtonProps {
    /** `main` changes the orchestrator, `plain` gives up. */
    kind?: 'main' | 'quiet' | 'plain';
    wide?: boolean;
    disabled?: boolean;
    /** The accessible name, when what is written is only a sign. */
    label?: string;
    onClick?: () => void;
    children: ReactNode;
}

export function Button({ kind = 'quiet', wide, disabled, label, onClick, children }: ButtonProps) {
    return (
        <button type="button" disabled={disabled} onClick={onClick} aria-label={label}
            className={`${styles.button} ${styles[kind]} ${wide ? styles.wide : ''}`}>
            {children}
        </button>
    );
}
