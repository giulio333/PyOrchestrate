// The arguments of a call, from what is written in the fields of its form.
import type { Schema } from '../api/types';

export type Field = 'boolean' | 'choice' | 'text' | 'number' | 'json';

/** The schema without the `null` it may also be. */
function plain(schema: Schema): Schema {
    const rest = schema.anyOf?.filter(item => item.type !== 'null');
    return rest?.length === 1 ? rest[0]! : schema;
}

export function fieldOf(schema: Schema): Field {
    const { type, enum: choices } = plain(schema);
    if (choices) return 'choice';
    if (type === 'boolean') return 'boolean';
    if (type === 'string') return 'text';
    if (type === 'integer' || type === 'number') return 'number';
    return 'json';
}

export const choicesOf = (schema: Schema): string[] =>
    (fieldOf(schema) === 'boolean' ? [true, false] : plain(schema).enum ?? [])
        .map(value => JSON.stringify(value));

/**
 * An argument that can be left out is, when nothing is written. What does not fit is
 * sent as it can be: the Service tells why it refuses it.
 */
export function argumentsOf(
    input: Schema, written: Record<string, string>,
): { values: Record<string, unknown> } | { wrong: string } {
    const required = new Set(input.required);
    const values: Record<string, unknown> = {};
    for (const [name, schema] of Object.entries(input.properties ?? {})) {
        const text = written[name] ?? '';
        const field = fieldOf(schema);
        if (text === '' && !(required.has(name) && field === 'text')) {
            if (required.has(name)) return { wrong: `${name} is required.` };
            continue;
        }
        if (field === 'text') values[name] = text;
        else {
            try {
                values[name] = JSON.parse(text);
            } catch {
                return { wrong: `${name} is not valid ${field === 'number' ? 'number' : 'JSON'}.` };
            }
        }
    }
    return { values };
}
