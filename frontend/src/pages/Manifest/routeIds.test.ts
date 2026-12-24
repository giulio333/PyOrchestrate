import { expect, test } from 'vitest';
import { follow } from './routeIds';

const ids = (routes: { id: number }[]) => routes.map(route => route.id);

test('a Route keeps its place in the page when another goes, or when it moves', () => {
    const first = follow([], ['/a', '/b', '/c']);
    expect(ids(first)).toEqual([1, 2, 3]);
    expect(ids(follow(first, ['/b', '/c']))).toEqual([2, 3]);
    expect(ids(follow(first, ['/c', '/a', '/b']))).toEqual([3, 1, 2]);
});

test('and when its own path changes', () => {
    const first = follow([], ['/a', '/b']);
    const renamed = follow(first, ['/a', '/z']);
    expect(renamed).toEqual([{ id: 1, path: '/a' }, { id: 2, path: '/z' }]);
    expect(ids(follow(renamed, ['/z']))).toEqual([2]);
});

test('a new one has a number of its own, also after others went', () => {
    const first = follow([], ['/a', '/b']);
    expect(ids(follow(first, ['/a', '/b', '/c']))).toEqual([1, 2, 3]);
    const less = follow(first, ['/b']);
    expect(ids(follow(less, ['/b', '/d']))).toEqual([2, 3]);
});

test('two of the same path, as a draft may have, are two', () => {
    expect(ids(follow([], ['/a', '/a']))).toEqual([1, 2]);
    expect(ids(follow(follow([], ['/a']), ['/a', '/a']))).toEqual([1, 2]);
});

test('nothing new, the same list', () => {
    const first = follow([], ['/a']);
    expect(follow(first, ['/a'])).toBe(first);
});
