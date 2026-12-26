// What differs between two configurations, told in words. Values are compared with
// their type: the text 5 and the number 5 are not the same.
import type { ManifestView } from '../../api/types';
import { isData } from './edits';

export interface Difference {
    /** A Route goes by its address, not by its position. */
    path: string[];
    before?: string;
    after?: string;
}

/** `value` as it is told; `is` is the value itself, with its type. */
type Values = Map<string, { path: string[]; value: string; is: string }>;

/** Quoted when it would pass for a value of another type, for none, or for a quoted one. */
export const quoted = (text: string) =>
    (isData(text) || text === '' || text.startsWith('"') ? JSON.stringify(text) : text);

function leafOf(value: unknown): string | null {
    if (typeof value === 'string') return quoted(value);
    if (typeof value !== 'object' || value === null) return String(value);
    if (Array.isArray(value)) {
        if (!value.length) return 'none';
        return value.every(item => typeof item !== 'object') ? value.join(', ') : null;
    }
    const { text, string } = value as { text?: unknown; string?: unknown };
    if (typeof text === 'string') return text;
    return typeof string === 'string' ? quoted(string) : null;
}

/** A section, or the settings of a workload: left empty, it is as if it was not there. */
const saysNothing = ([section, name, part, ...more]: string[]) => name === undefined
    || ((section === 'deployments' || section === 'jobs') && (part === 'config' || part === 'configRefs') && !more.length);

function flatten(value: unknown, path: string[] = [], found: Values = new Map()): Values {
    const leaf = leafOf(value);
    const set = (told: string) =>
        found.set(JSON.stringify(path), { path, value: told, is: JSON.stringify(value) });
    if (leaf !== null) return set(leaf);
    if (Array.isArray(value)) {
        value.forEach((item: { path?: unknown } | null, index) =>
            flatten(item, [...path, String(item?.path || index)], found));
        return found;
    }
    const entries = Object.entries(value as object);
    if (!entries.length && !saysNothing(path)) set('empty');
    for (const [key, item] of entries) flatten(item, [...path, key], found);
    return found;
}

export function differences(before: ManifestView, after: ManifestView): Difference[] {
    const old = flatten(before);
    const now = flatten(after);
    const found: Difference[] = [];
    for (const [key, { path, value, is }] of now) {
        const was = old.get(key);
        if (was?.is !== is) found.push({ path, before: was?.value, after: value });
    }
    for (const [key, { path, value }] of old) if (!now.has(key)) found.push({ path, before: value });
    return found;
}

/** What differs, one line each: `deployments.app.replicas, from 1 to 3`. */
export function compare(before: ManifestView, after: ManifestView): string[] {
    return differences(before, after).map(({ path, before: was, after: is }) => {
        const name = path.join('.');
        if (is === undefined) return `${name}, removed`;
        return was === undefined ? `${name}, added, ${is}` : `${name}, from ${was} to ${is}`;
    });
}
