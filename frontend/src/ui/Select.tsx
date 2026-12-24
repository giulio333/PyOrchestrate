import { type Ref, useId } from 'react';
import { Chevron } from './Chevron';
import { Labelled, type LabelledProps, naming } from './Labelled';
import styles from './Select.module.css';

export interface SelectProps extends LabelledProps {
    value: string;
    /** A value that is not among them is shown all the same. */
    options: { value: string; label: string }[];
    onChange: (value: string) => void;
    onLeave?: () => void;
    selectRef?: Ref<HTMLSelectElement>;
}

/** One of several, in the look of a Field. */
export function Select(props: SelectProps) {
    const { value, options, onChange, onLeave, disabled, selectRef } = props;
    const id = useId();
    const known = options.some(option => option.value === value);
    return (
        <Labelled {...props} id={id}>
            <div className={styles.select}>
                <select {...naming(id, props)} ref={selectRef} value={value} disabled={disabled}
                    onChange={event => onChange(event.target.value)} onBlur={onLeave}>
                    {!known && <option value={value}>{value}</option>}
                    {options.map(option => (
                        <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                </select>
                <Chevron />
            </div>
        </Labelled>
    );
}
