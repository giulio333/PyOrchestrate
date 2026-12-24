import { Component, type KeyboardEvent, type Ref, useId } from 'react';
import { Labelled, type LabelledProps, naming } from './Labelled';

export interface FieldProps extends LabelledProps {
    value: string;
    onChange?: (value: string) => void;
    /** The field is left, or Enter is pressed in it. */
    onLeave?: () => void;
    placeholder?: string;
    /** `password` hides what is typed. */
    type?: 'text' | 'password';
    /** A phone shows its figures. */
    numeric?: boolean;
    /** Room for line breaks, which an <input> would drop. */
    multiline?: boolean;
    /** The input, to give it the focus. */
    inputRef?: Ref<HTMLInputElement>;
}

type Box = HTMLInputElement | HTMLTextAreaElement;

/**
 * A value that changes by itself while all of it is selected stays selected: what is
 * typed next takes its place, instead of being added to it. A class, because only a
 * class can look at the selection just before the new value is written.
 */
class KeepSelected extends Component<{ id: string; value: string }> {
    override getSnapshotBeforeUpdate({ value }: { value: string }): Box | null {
        const box = document.getElementById(this.props.id) as Box;
        // Typed in the field, the text is there already.
        const changes = value !== this.props.value && box.value === value;
        const whole = box.selectionStart === 0 && box.selectionEnd === value.length;
        return changes && value && whole && box === document.activeElement ? box : null;
    }

    override componentDidUpdate(_: object, __: object, box: Box | null) {
        box?.select();
    }

    override render() {
        return null;
    }
}

/** A value kept as the text it is: `10.0` stays `10.0`. */
export function Field(props: FieldProps) {
    const { value, onChange, onLeave, placeholder, disabled, type, numeric, multiline, inputRef } = props;
    const id = useId();
    const common = {
        ...naming(id, props), value, placeholder, disabled,
        readOnly: !onChange, autoComplete: 'off', spellCheck: false, onBlur: onLeave,
        onChange: ({ target }: { target: Box }) => onChange?.(target.value),
    };
    const enter = (event: KeyboardEvent) => { if (event.key === 'Enter') onLeave?.(); };
    return (
        <Labelled {...props} id={id}>
            <KeepSelected id={id} value={value} />
            {multiline
                ? <textarea {...common} rows={value.split('\n').length} />
                : <input {...common} ref={inputRef} type={type} onKeyDown={enter}
                    inputMode={numeric ? 'numeric' : undefined} />}
        </Labelled>
    );
}
