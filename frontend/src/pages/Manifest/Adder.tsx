// A form that adds something: a resource, or a value to a ConfigMap. It is a button
// until it is asked for, so that it is not taken for something that is there. What is
// written in it is no draft yet, and is kept like one.
import { useEffect, useRef, useState } from 'react';
import { Button } from '../../ui/Button';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import type { ManifestView } from '../../api/types';
import { type Part, valuesOf } from './adding';
import { viewOf } from './draft';
import type { Build } from './edits';
import styles from './Manifest.module.css';
import { Controls } from './Parts';
import { useDraft } from './useDraft';

interface AdderProps {
    /** What it makes, before anything of it exists. */
    title: string;
    /** `Add Deployment`, which is also what it goes by. */
    label: string;
    /** The accessible name, when several forms add the same kind of thing. */
    name?: string;
    parts: Part[];
    /** The names in use: the same one again would replace what is there. */
    taken: (view: ManifestView) => string[];
    add: (...values: string[]) => Build;
}

const NONE: string[] = [];

function useAdder({ label, name = label, parts, taken, add }: AdderProps) {
    const { store, state } = useDraft();
    const written = state.adding[name] ?? NONE;
    // What is drawn may be a moment behind.
    const latest = () => store.state.adding[name] ?? NONE;
    const [refused, setRefused] = useState<{ at: number; why: string } | null>(null);
    const keep = (values: string[]) =>
        store.dispatch({ type: 'adding', key: name, values });
    const write = (at: number, value: string) => {
        setRefused(null);
        keep(parts.map((_, i) => (i === at ? value : latest()[i] ?? '')));
    };
    /** Whether there was something to send, and if not where to look. */
    const send = (): number | null => {
        const refuse = (at: number, why: string) => { setRefused({ at, why }); return at; };
        const sent = latest();
        const values = valuesOf(parts, sent);
        const empty = values.indexOf('');
        if (empty >= 0) return refuse(empty, 'Must not be empty');
        const first = values[0]!;
        const exists = `${first} already exists`;
        if (taken(viewOf(store.state)).includes(first)) return refuse(0, exists);
        keep([]);
        void store.edit((view, known) => {
            // Added meanwhile, by an edit that was on its way.
            if (taken(view).includes(first)) throw new Error(exists);
            return add(...values)(view, known);
        }).then(added => {
            // Not over what has been written since.
            if (!added && !latest().some(Boolean)) keep(sent);
        });
        return null;
    };
    const clear = () => { setRefused(null); keep([]); };
    return { written, values: valuesOf(parts, written), refused, write, send, clear };
}

/** Open once asked for, and as long as something is written in it. */
function useOpen(written: string[]) {
    const [asked, setOpen] = useState(false);
    const open = asked || written.some(Boolean);
    const box = useRef<HTMLDivElement>(null);
    const move = useRef(false);
    // What was pressed is gone: to the first field, or back to the button.
    useEffect(() => {
        if (!move.current) return;
        move.current = false;
        box.current!.querySelector<HTMLElement>(open ? 'input, select' : 'button')?.focus();
    });
    const toggle = (to: boolean) => { move.current = true; setOpen(to); };
    // What brought it up may be what is now being erased.
    const stay = () => setOpen(true);
    return { open, box, toggle, stay };
}

function Fields(props: AdderProps) {
    const { title, label, name, parts } = props;
    const { written, values, refused, write, send, clear } = useAdder(props);
    const { open, box, toggle, stay } = useOpen(written);
    const press = () => {
        const at = send();
        if (at === null) toggle(false);
        else box.current!.querySelectorAll<HTMLElement>('input, select')[at]?.focus();
    };
    if (!open) {
        return (
            <div ref={box} className={styles.adder}>
                <div className={styles.opener}>
                    <Button label={name} onClick={() => toggle(true)}>{label}</Button>
                </div>
            </div>
        );
    }
    return (
        <div ref={box} className={styles.adder}>
            <h3>{title}</h3>
            {parts.map((part, i) => {
                const common = {
                    label: part.label, name: part.name,
                    onChange: (value: string) => { stay(); write(i, value); },
                    error: refused?.at === i ? refused.why : undefined,
                };
                return part.options
                    ? <Select key={part.name} {...common} value={values[i]!} options={part.options} />
                    : <Field key={part.name} {...common} value={written[i] ?? ''} />;
            })}
            <div className={styles.add}>
                <Button label={name} onClick={press}>{label}</Button>
                <Button kind="plain" label={`Cancel ${name ?? label}`}
                    onClick={() => { clear(); toggle(false); }}>
                    Cancel
                </Button>
            </div>
        </div>
    );
}

export const Adder = (props: AdderProps) => <Controls><Fields {...props} /></Controls>;
