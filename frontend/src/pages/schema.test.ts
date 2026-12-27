import { describe, expect, test } from 'vitest';
import type { Schema } from '../api/types';
import { type Piece, signatureOf, valueOf } from './schema';

const text = (pieces: Piece[]) => pieces.map(([piece]) => piece).join('');
const NONE: Schema = { type: 'object', properties: {}, required: [] };
const reading: Schema = {
    type: 'object', additionalProperties: false,
    properties: { path: { type: 'string' }, free: { type: 'number' } },
    required: ['path'],
};

describe('a capability written as code', () => {
    test('plain values, lists, maps and choices', () => {
        expect(text(valueOf({ type: 'integer' }))).toBe('integer');
        expect(text(valueOf({ type: 'array', items: { type: 'string' } }))).toBe('string[]');
        expect(text(valueOf({ type: 'array' }))).toBe('array');
        expect(text(valueOf({ type: 'object', additionalProperties: { type: 'number' } })))
            .toBe('{ [key]: number }');
        expect(text(valueOf({ enum: ['a', 'b'] }))).toBe('"a" | "b"');
        expect(text(valueOf({ type: 'array', items: { enum: [1, 2] } }))).toBe('(1 | 2)[]');
        expect(text(valueOf({}))).toBe('any');
    });

    test('an object, one field a line, and one that may be missing', () => {
        expect(text(valueOf({ anyOf: [reading, { type: 'null' }] })))
            .toBe('{\n  path: string\n  free?: number\n} | null');
    });

    test('a few plain arguments stay on the line, many or nested do not', () => {
        expect(text(signatureOf('status', NONE, { type: 'string' }))).toBe('status() → string');
        const one: Schema = { properties: { check: { type: 'boolean' } }, required: ['check'] };
        expect(text(signatureOf('status', one))).toBe('status(check: boolean)');
        const nested: Schema = { properties: { at: reading }, required: ['at'] };
        expect(text(signatureOf('save', nested)))
            .toBe('save(\n  at: {\n    path: string\n    free?: number\n  }\n)');
    });

    test('what is coloured apart', () => {
        const kinds = signatureOf('status', NONE, { type: 'null' }).map(([, kind]) => kind);
        expect(kinds).toEqual(['name', 'mark', 'mark', 'mark', 'none']);
    });
});
