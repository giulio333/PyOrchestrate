import type { ReactNode } from 'react';
import styles from './Button.module.css';

export interface ButtonProps {
    /** `main` changes the orchestrator, `plain` gives up. */
    kind?: 'main' | 'quiet' | 'plain';
    wide?: boolean;
    disabled?: boolean;
    /** As disabled, but the focus stays on it. */
    blocked?: boolean;
    /** The accessible name, when what is written is only a sign. */
    label?: string;
    onClick?: () => void;
    /** Sends the form around it. */
    submit?: boolean;
    children: ReactNode;
}

export function Button(props: ButtonProps) {
    const { kind = 'quiet', wide, disabled, blocked, label, onClick, submit, children } = props;
    return (
        <button type={submit ? 'submit' : 'button'} disabled={disabled} aria-disabled={blocked || undefined}
            onClick={blocked ? undefined : onClick} aria-label={label}
            className={`${styles.button} ${styles[kind]} ${wide ? styles.wide : ''}`}>
            {children}
        </button>
    );
}
