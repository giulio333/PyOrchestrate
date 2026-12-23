import { expect, test } from 'vitest';
import css from './tokens.css?raw';
import tokens from './tokens.json';

const [light = '', dark = ''] = css.split('@media (prefers-color-scheme: dark)');

function declared(block: string): Record<string, string> {
    const found = block.matchAll(/--([a-z0-9-]+):\s*([^;]+);/g);
    return Object.fromEntries([...found].map(match => [match[1], match[2]]));
}

// "{ink}" in tokens.json names another token.
const value = (text: string) => text.replace(/\{([^}]+)\}/g, 'var(--$1)');

const fixed = [
    ...tokens.spacing.tokens,
    ...tokens.radius.tokens,
    ...tokens.duration.tokens,
    ...tokens.easing.tokens,
];

test('the light theme holds every token of the design system', () => {
    expect(declared(light)).toEqual(Object.fromEntries([
        ...tokens.color.tokens.map(item => [item.name, value(item.value.light)]),
        ...Object.entries(tokens.type.families).map(([name, font]) => [`font-${name}`, font]),
        ...fixed.map(item => [item.name, item.value]),
    ]));
});

test('the dark theme gives every colour its dark value', () => {
    expect(declared(dark)).toEqual(Object.fromEntries(
        tokens.color.tokens.map(item => [item.name, value(item.value.dark)])));
});
