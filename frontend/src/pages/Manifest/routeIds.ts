// A Route has nothing but its path to go by, and its path can be edited. Here each has
// a number of its own, by which its fields, their edits and its removal find it.
import type { ManifestView } from '../../api/types';
import { type Edit, routesOf } from './edits';

export interface Known {
    id: number;
    path: string;
}

/** Those of a view, in its order, and the number of the next one: none is used twice. */
export interface RouteIds {
    known: Known[];
    next: number;
}

export const NO_ROUTES: RouteIds = { known: [], next: 1 };

const pathsOf = (view: ManifestView) => routesOf(view).map(route => String(route?.path));

/** Those of `view`, whoever made it: the same path is the same Route, another a new one. */
export function matched(routes: RouteIds, view: ManifestView): RouteIds {
    const paths = pathsOf(view);
    const { known } = routes;
    if (paths.length === known.length && paths.every((path, i) => known[i]!.path === path)) {
        return routes;
    }
    const left = [...known];
    let { next } = routes;
    return {
        known: paths.map(path => {
            const at = left.findIndex(item => item.path === path);
            return at < 0 ? { id: next++, path } : left.splice(at, 1)[0]!;
        }),
        next,
    };
}

/** Those of `view`, which `edits` made of the view that `before` are of. */
export function replayed(
    before: Known[], edits: Edit[], view: ManifestView, next: number,
): RouteIds {
    let ids = before.map(({ id }) => id);
    for (const { op, path: [section, , index, ...rest] } of edits) {
        if (section !== 'gateway') continue;
        if (typeof index !== 'number') ids = op === 'remove' ? [] : ids;
        else if (op === 'remove' && !rest.length) ids.splice(index, 1);
        else if (index === ids.length) ids.push(next++);
    }
    return { known: pathsOf(view).map((path, i) => ({ id: ids[i] ?? next++, path })), next };
}
