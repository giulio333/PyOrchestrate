import { describe, expect, test } from 'vitest';
import type { Schema } from '../api/types';
import { argumentsOf, choicesOf, fieldOf } from './call';

const input: Schema = {
    properties: {
        name: { type: 'string' }, count: { type: 'integer' }, dry: { type: 'boolean' },
        unit: { anyOf: [{ enum: ['c', 'f'] }, { type: 'null' }] },
        tags: { type: 'array', items: { type: 'string' } },
    },
    required: ['name', 'count'],
};

describe('the form of a call', () => {
    test('the field of each argument', () => {
        expect(Object.values(input.properties!).map(fieldOf))
            .toEqual(['text', 'number', 'boolean', 'choice', 'json']);
        expect(choicesOf(input.properties!.unit!)).toEqual(['"c"', '"f"']);
        expect(choicesOf(input.properties!.dry!)).toEqual(['true', 'false']);
    });

    test('what is written becomes the values, and what is left empty is not sent', () => {
        expect(argumentsOf(input, {
            name: '', count: '3', dry: 'false', unit: '"c"', tags: '["a"]',
        })).toEqual({ values: { name: '', count: 3, dry: false, unit: 'c', tags: ['a'] } });
        expect(argumentsOf(input, { name: 'a', count: '1' }))
            .toEqual({ values: { name: 'a', count: 1 } });
    });

    test('what is missing or cannot be read is told before sending', () => {
        expect(argumentsOf(input, { name: 'a' })).toEqual({ wrong: 'count is required.' });
        expect(argumentsOf(input, { name: 'a', count: '1', tags: '[' }))
            .toEqual({ wrong: 'tags is not valid JSON.' });
    });
});
