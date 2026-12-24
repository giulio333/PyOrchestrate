// A Route has nothing but its path to go by, and its path can be edited: its fields
// must stay the same ones on the page, with whatever is being typed in them.

export interface Known {
    id: number;
    path: string;
}

/** The Routes of now, each with the id it had: by its path, else by its position. */
export function follow(before: Known[], paths: string[]): Known[] {
    if (paths.length === before.length && paths.every((path, i) => before[i]!.path === path)) {
        return before;
    }
    const left = new Set(before);
    let last = Math.max(0, ...before.map(item => item.id));
    const take = (item: Known | undefined) => {
        if (!item || !left.has(item)) return undefined;
        left.delete(item);
        return item.id;
    };
    const known = paths.map(path => take(before.find(item => left.has(item) && item.path === path)));
    return paths.map((path, i) => ({ path, id: known[i] ?? take(before[i]) ?? (last += 1) }));
}
