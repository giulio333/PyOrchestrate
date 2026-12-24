// A form that adds something: a resource, or a value to a ConfigMap. What is written
// in it is no draft yet, and is kept like one.
import { useRef, useState } from 'react';
import { Button } from '../../ui/Button';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import type { ManifestView } from '../../api/types';
import { viewOf } from './draft';
import { type Build, isData } from './edits';
import styles from './Manifest.module.css';
import { useDraft } from './useDraft';

export interface Part {
    label: string;
    name: string;
    /** To choose from, instead of writing. */
    options?: { value: string; label: string }[];
    /** What is chosen until the person chooses, from what is written before it. */
    suggested?: (values: string[]) => string;
    /** Kept as it is written, spaces included. */
    exact?: boolean;
}

/** A new value has no type yet: the choice follows the text until it is made. */
export const typedValue = (name: string): Part[] => [
    { label: 'Value', name, exact: true },
    {
        label: 'Read the value as', name: `Read the value as, ${name}`,
        options: [{ value: 'text', label: 'Text' },
            { value: 'data', label: 'Number, list or YAML' }],
        suggested: values => (isData(values.at(-1) ?? '') ? 'data' : 'text'),
    },
];

/** What each part holds: what was written or chosen, else what is suggested. */
export function valuesOf(parts: Part[], written: string[]): string[] {
    const values: string[] = [];
    parts.forEach(({ options, suggested, exact }, i) => {
        const known = options?.some(option => option.value === written[i]);
        const own = options && !known ? '' : written[i] ?? '';
        const text = exact ? own : own.trim();
        values.push(text || (suggested?.(values) ?? options?.[0]?.value ?? ''));
    });
    return values;
}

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
        void store.edit(view => {
            // Added meanwhile, by an edit that was on its way.
            if (taken(view).includes(first)) throw new Error(exists);
            return add(...values)(view);
        }).then(added => {
            // Not over what has been written since.
            if (!added && !latest().some(Boolean)) keep(sent);
        });
        return null;
    };
    return { written, values: valuesOf(parts, written), refused, write, send };
}

export function Adder(props: AdderProps) {
    const { title, label, name, parts } = props;
    const { written, values, refused, write, send } = useAdder(props);
    const box = useRef<HTMLDivElement>(null);
    const press = () => {
        const at = send();
        if (at !== null) box.current!.querySelectorAll<HTMLElement>('input, select')[at]?.focus();
    };
    return (
        <div ref={box} className={styles.adder}>
            <h3>{title}</h3>
            {parts.map((part, i) => {
                const common = {
                    label: part.label, name: part.name, onChange: (value: string) => write(i, value),
                    error: refused?.at === i ? refused.why : undefined,
                };
                return part.options
                    ? <Select key={part.name} {...common} value={values[i]!} options={part.options} />
                    : <Field key={part.name} {...common} value={written[i] ?? ''} />;
            })}
            <div className={styles.add}><Button label={name} onClick={press}>{label}</Button></div>
        </div>
    );
}
