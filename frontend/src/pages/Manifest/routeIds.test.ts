import { expect, test } from 'vitest';
import type { ManifestView } from '../../api/types';
import { addRoute, type Edit, removeRoute, renameRoute, setText } from './edits';
import { manifest } from './fake';
import { matched, NO_ROUTES, replayed, type RouteIds } from './routeIds';

const viewOf = (...paths: string[]): ManifestView =>
    ({ gateway: { routes: paths.map(path => ({ path, service: 'app' })) } });
const of = (...paths: string[]) => matched(NO_ROUTES, viewOf(...paths));
const ids = ({ known }: RouteIds) => known.map(({ id }) => id);

/** What is left of `routes` after an edit of the form, which gives `paths`. */
const after = (routes: RouteIds, edits: Edit[], ...paths: string[]) =>
    replayed(routes.known, edits, viewOf(...paths), routes.next);

test('a Route is the one of the same path, whatever its place', () => {
    const first = of('/a', '/b', '/c');
    expect(ids(first)).toEqual([1, 2, 3]);
    expect(ids(matched(first, viewOf('/b', '/c')))).toEqual([2, 3]);
    expect(ids(matched(first, viewOf('/c', '/a', '/b')))).toEqual([3, 1, 2]);
    expect(matched(first, viewOf('/a', '/b', '/c'))).toBe(first);
    expect(matched(NO_ROUTES, {})).toBe(NO_ROUTES);
});

test('one of another path is another, also in the same place', () => {
    // Someone else may have removed the one that was there.
    expect(ids(matched(of('/a', '/b'), viewOf('/z', '/b')))).toEqual([3, 2]);
});

test('an edit of the form keeps it the same one, under another path', () => {
    const first = of('/a', '/b');
    const edits = renameRoute(first.known[1]!, '/z')(viewOf('/a', '/b'), first.known);
    expect(after(first, edits, '/a', '/z').known)
        .toEqual([{ id: 1, path: '/a' }, { id: 2, path: '/z' }]);
});

test('and takes away that one alone, also of two of one path', () => {
    const first = of('/a', '/a', '/b');
    const view = viewOf('/a', '/a', '/b');
    const edits = removeRoute(first.known[0]!, manifest())(view, first.known);
    expect(ids(after(first, edits, '/a', '/b'))).toEqual([2, 3]);
    expect(ids(after(first, [{ op: 'remove', path: ['gateway'] }]))).toEqual([]);
});

test('no number is used twice, also after the last one went', () => {
    const first = of('/a', '/b');
    const less = after(first, [{ op: 'remove', path: ['gateway', 'routes', 1] }], '/a');
    const more = after(less, addRoute('/c', 'app', 8001)(viewOf('/a'), less.known), '/a', '/c');
    expect(ids(more)).toEqual([1, 3]);
    expect(ids(matched(more, viewOf('/a', '/b')))).toEqual([1, 4]);
});

test('an edit of something else leaves them all', () => {
    const first = of('/a');
    expect(after(first, [setText(['orchestrator', 'maxWorkers'], '2')], '/a')).toEqual(first);
});
