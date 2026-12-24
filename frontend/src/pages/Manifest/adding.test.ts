import { describe, expect, test } from 'vitest';
import { type Part, typedValue, valuesOf } from './adding';

const PARTS: Part[] = [{ label: 'Key', name: 'key' }, ...typedValue('value')];

describe('Read the value as', () => {
    const as = (value: string, chosen = '') => valuesOf(PARTS, ['k', value, chosen])[2];

    test('follows the text until the person makes the choice', () => {
        expect(['', 'floor-3', '5', '#ff0000', '[1, 2', '[1, 2]', 'true'].map(text => as(text)))
            .toEqual(['text', 'text', 'data', 'text', 'text', 'data', 'data']);
    });

    test('then stays, whatever is written', () => {
        expect(['5', 'floor-3', '[1, 2]'].map(text => as(text, 'text')))
            .toEqual(['text', 'text', 'text']);
        expect(['5', 'floor-3'].map(text => as(text, 'data'))).toEqual(['data', 'data']);
    });

    test('begins again with the next value', () => {
        expect(valuesOf(PARTS, [])).toEqual(['', '', 'text']);
        expect(valuesOf(PARTS, ['k', '5'])).toEqual(['k', '5', 'data']);
    });
});

test('names lose the spaces around them, a value keeps them', () => {
    expect(valuesOf(PARTS, [' k ', ' a ', ''])).toEqual(['k', ' a ', 'text']);
});

test('what can only be chosen is the first, and again when the one chosen is gone', () => {
    const parts = (...names: string[]): Part[] => [{ label: 'Name', name: 'name' }, {
        label: 'Agent', name: 'agent', options: names.map(name => ({ value: name, label: name })),
    }];
    expect(valuesOf(parts('A', 'B'), ['x'])).toEqual(['x', 'A']);
    expect(valuesOf(parts('A', 'B'), ['x', 'B'])).toEqual(['x', 'B']);
    expect(valuesOf(parts('A'), ['x', 'B'])).toEqual(['x', 'A']);
});
