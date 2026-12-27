// A capability written as code, from the JSON Schema of its arguments and its result.
import type { Schema } from '../api/types';

/** What a piece is, to colour it. */
export type Kind = 'name' | 'word' | 'type' | 'value' | 'none' | 'mark';
export type Piece = [text: string, kind: Kind];

const mark = (text: string): Piece => [text, 'mark'];
const pad = (depth: number) => mark('  '.repeat(depth));

/** `a: T` for each, with `?` on those that can be left out. */
function entries(schema: Schema): [string, Schema, boolean][] {
    const required = new Set(schema.required);
    return Object.entries(schema.properties ?? {})
        .map(([name, value]) => [name, value, !required.has(name)]);
}

const entry = (name: string, value: Schema, optional: boolean, depth: number): Piece[] =>
    [[name, 'word'], mark(optional ? '?: ' : ': '), ...valueOf(value, depth)];

/** One entry a line, indented under what holds them. */
const block = (schema: Schema, depth: number): Piece[] => entries(schema).flatMap(
    ([name, value, optional]) => [
        pad(depth + 1), ...entry(name, value, optional, depth + 1), mark('\n'),
    ]);

export function valueOf(schema: Schema, depth = 0): Piece[] {
    if (schema.anyOf || schema.enum) {
        const found = schema.anyOf?.map(item => valueOf(item, depth)) ?? schema.enum!.map(
            (item): Piece[] => [[JSON.stringify(item), 'value']]);
        return found.flatMap((pieces, i) => (i ? [mark(' | '), ...pieces] : pieces));
    }
    if (schema.type === 'array' && schema.items) {
        const item = valueOf(schema.items, depth);
        return schema.items.anyOf || schema.items.enum
            ? [mark('('), ...item, mark(')[]')] : [...item, mark('[]')];
    }
    if (schema.additionalProperties) {
        return [mark('{ [key]: '), ...valueOf(schema.additionalProperties, depth), mark(' }')];
    }
    if (entries(schema).length) return [mark('{\n'), ...block(schema, depth), pad(depth), mark('}')];
    const type = schema.type ?? 'any';
    return [[type, type === 'null' ? 'none' : 'type']];
}

/** `name(a: T, b?: U) → R`, one argument a line where they do not fit side by side. */
export function signatureOf(name: string, input: Schema, output?: Schema): Piece[] {
    const given = entries(input);
    const long = given.length > 2 || given.some(([, value]) => entries(value).length > 0);
    const inside: Piece[] = long
        ? [mark('\n'), ...block(input, 0)]
        : given.flatMap(([argument, value, optional], i) =>
            [...(i ? [mark(', ')] : []), ...entry(argument, value, optional, 0)]);
    return [
        [name, 'name'], mark('('), ...inside, mark(')'),
        ...(output ? [mark(' → '), ...valueOf(output)] : []),
    ];
}
