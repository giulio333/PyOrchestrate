import type { CSSProperties } from 'react';
import styles from './Choice.module.css';

export interface ChoiceProps {
    label: string;
    options: { value: string; label: string }[];
    value: string;
    onChange: (value: string) => void;
}

export function Choice({ label, options, value, onChange }: ChoiceProps) {
    const index = Math.max(0, options.findIndex(option => option.value === value));
    return (
        <div className={styles.choice} role="group" aria-label={label}>
            <div className={styles.selection} aria-hidden="true"
                style={{ '--index': index } as CSSProperties} />
            {options.map(option => (
                <button key={option.value} type="button" aria-pressed={option.value === value}
                    onClick={() => onChange(option.value)}>
                    {option.label}
                </button>
            ))}
        </div>
    );
}
