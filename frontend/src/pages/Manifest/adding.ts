// What the forms that add something hold, before anything of it exists.
import { isData } from './edits';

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
