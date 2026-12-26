import type { CSSProperties, FocusEvent } from 'react';
import styles from './Choice.module.css';

export interface ChoiceProps {
    label: string;
    options: { value: string; label: string }[];
    /** One that is not among the options leaves them all unpressed. */
    value: string;
    onChange: (value: string) => void;
    onLeave?: () => void;
    /** The id of what says more about it, such as why the value was not taken. */
    describedBy?: string;
}

export function Choice({ label, options, value, onChange, onLeave, describedBy }: ChoiceProps) {
    const index = options.findIndex(option => option.value === value);
    const left = (event: FocusEvent) => {
        if (!event.currentTarget.contains(event.relatedTarget)) onLeave?.();
    };
    return (
        <div className={styles.choice} role="group" aria-label={label}
            aria-describedby={describedBy} onBlur={left}>
            {index >= 0 && (
                <div className={styles.selection} aria-hidden="true"
                    style={{ '--index': index } as CSSProperties} />
            )}
            {options.map(option => (
                <button key={option.value} type="button" aria-pressed={option.value === value}
                    onClick={() => onChange(option.value)}>
                    {option.label}
                </button>
            ))}
        </div>
    );
}
