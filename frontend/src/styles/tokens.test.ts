import { expect, test } from 'vitest';
import css from './tokens.css?raw';
import tokens from './tokens.json';

const TEXT = ['ink', 'ink-soft', 'good', 'bad', 'warn', 'info'];

function declared(block: string): Record<string, string> {
    const found = block.matchAll(/--([a-z0-9-]+):\s*([^;]+);/g);
    return Object.fromEntries([...found].map(match => [match[1], match[2]]));
}

// "{ink}" in tokens.json names another token.
const value = (text: string) => text.replace(/\{([^}]+)\}/g, 'var(--$1)');

/** Both themes in one value, unless they have the same. */
function colour({ light, dark }: { light: string; dark: string }) {
    return light === dark ? value(light) : `light-dark(${value(light)}, ${value(dark)})`;
}

const fixed = [
    ...tokens.spacing.tokens,
    ...tokens.radius.tokens,
    ...tokens.duration.tokens,
    ...tokens.easing.tokens,
];

test('the styles hold every token of the design system, in both themes', () => {
    expect(declared(css)).toEqual(Object.fromEntries([
        ...tokens.color.tokens.map(item => [item.name, colour(item.value)]),
        ...Object.entries(tokens.type.families).map(([name, font]) => [`font-${name}`, font]),
        ...fixed.map(item => [item.name, item.value]),
    ]));
});

/** The contrast of WCAG between two colours, as #rrggbb. */
function contrast(one: string, other: string): number {
    const [low, high] = [one, other].map(hex => [1, 3, 5]
        .map(at => parseInt(hex.slice(at, at + 2), 16) / 255)
        .map(c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
        .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i]!, 0))
        .sort((a, b) => a - b);
    return (high! + 0.05) / (low! + 0.05);
}

test.each(['light', 'dark'] as const)('what is written reads, in the %s theme', theme => {
    const of = (name: string) =>
        tokens.color.tokens.find(item => item.name === name)!.value[theme];
    for (const name of TEXT) {
        expect(contrast(of(name), of('page')), name).toBeGreaterThanOrEqual(4.5);
    }
    expect(contrast(of('on-bad'), of('bad'))).toBeGreaterThanOrEqual(4.5);
});
