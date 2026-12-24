import { type Ref, useId } from 'react';
import { Cross } from './Cross';
import styles from './Field.module.css';

export interface FieldProps {
    label: string;
    value: string;
    onChange?: (value: string) => void;
    /** Where the value comes from, or what it was. */
    hint?: string;
    /** No room is left for a hint, and on a narrow page the label stays beside the field. */
    bare?: boolean;
    placeholder?: string;
    error?: string;
    disabled?: boolean;
    /** `password` hides what is typed. */
    type?: 'text' | 'password';
    /** The input, to give it the focus. */
    inputRef?: Ref<HTMLInputElement>;
}

/** A value kept as the text it is: `10.0` stays `10.0`. */
export function Field(props: FieldProps) {
    const { label, value, onChange, hint, placeholder, error, disabled, type, inputRef, bare } = props;
    const id = useId();
    const describedBy = [hint && `${id}hint`, error && `${id}error`].filter(Boolean).join(' ');
    return (
        <div className={`${styles.field} ${bare ? styles.bare : ''}`}>
            <label htmlFor={id}>{label}</label>
            <div className={styles.box}>
                <input id={id} ref={inputRef} type={type} value={value} placeholder={placeholder} disabled={disabled}
                    readOnly={!onChange} autoComplete="off" spellCheck={false}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={describedBy || undefined}
                    onChange={event => onChange?.(event.target.value)} />
            </div>
            {!bare && <span className={styles.hint} id={`${id}hint`}>{hint}</span>}
            {error && (
                <div className={styles.error} id={`${id}error`} role="alert">
                    <Cross />{error}
                </div>
            )}
        </div>
    );
}
