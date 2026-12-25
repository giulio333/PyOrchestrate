import { describe, expect, test } from 'vitest';
import { readingOf } from './whereabouts';

const HEIGHT = 900;
/** The places `a`, `b`, `c`... at these distances from the top of the window. */
const at = (...tops: number[]) => tops.map((top, i) => ({ key: 'abcdef'[i]!, top }));

describe('readingOf', () => {
    test('is the last one over the line', () => {
        expect(readingOf(at(-500, 40, 400), { height: HEIGHT, scrolled: 3000, most: 9000 }))
            .toBe('b');
    });

    test('is the first, before any has got there', () => {
        expect(readingOf(at(300, 700), { height: HEIGHT, scrolled: 0, most: 9000 })).toBe('a');
    });

    test('goes down to the last one at the end of the page', () => {
        const places = at(-300, 500, 700);
        expect(readingOf(places, { height: HEIGHT, scrolled: 9000, most: 9000 })).toBe('c');
        expect(readingOf(places, { height: HEIGHT, scrolled: 8550, most: 9000 })).toBe('b');
    });

    test('is the first when there is nothing to scroll', () => {
        expect(readingOf(at(200, 400, 600), { height: HEIGHT, scrolled: 0, most: 0 })).toBe('a');
    });

    test('begins at the first also when there is little to scroll', () => {
        const places = at(200, 400, 600);
        expect(readingOf(places, { height: HEIGHT, scrolled: 0, most: 50 })).toBe('a');
        expect(readingOf(places, { height: HEIGHT, scrolled: 50, most: 50 })).toBe('c');
    });

    test('is not thrown off by a page pulled past its end', () => {
        expect(readingOf(at(-300, 500), { height: HEIGHT, scrolled: 9060, most: 9000 })).toBe('b');
        expect(readingOf(at(300, 700), { height: HEIGHT, scrolled: -60, most: 100 })).toBe('a');
    });

    test('is nothing where there is nothing', () => {
        expect(readingOf([], { height: HEIGHT, scrolled: 0, most: 0 })).toBeUndefined();
    });
});
