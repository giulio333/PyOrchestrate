// What the search of the header finds.
import type { Agent, Workload } from '../api/types';

const MOST = 8;

export interface Found {
    label: string;
    href: string;
}

export const workloadHref = (name: string) => `/workloads/${encodeURIComponent(name)}`;

/**
 * The name the path of a page of `kind` asks for, null for another page. Read
 * from the raw path: the router would take `%2F` in a name for a slash.
 */
export function nameIn(
    pathname: string, kind: 'workloads' | 'agents',
): { name: string; readable: boolean } | null {
    const path = new RegExp(`^/${kind}/(.*)$`, 'is').exec(pathname)?.[1];
    if (path === undefined) return null;
    try {
        return { name: decodeURIComponent(path), readable: true };
    } catch {
        return { name: path, readable: false };
    }
}

/** Workloads and agents with the text in their name, those beginning with it first. */
export function search(query: string, workloads: Workload[], agents: Agent[]): Found[] {
    const text = query.trim().toLowerCase();
    if (!text) return [];
    const all = [
        ...workloads.map(({ name }) => ({ label: name, href: workloadHref(name) })),
        ...agents.flatMap(({ agent_name, workload }) => (workload === null
            ? [] : [{ label: agent_name, href: workloadHref(workload) }])),
    ];
    // The first replica is named as its workload: once is enough.
    const seen = new Set<string>();
    const found = all.filter(({ label, href }) => {
        const key = JSON.stringify([label, href]);
        if (seen.has(key) || !label.toLowerCase().includes(text)) return false;
        seen.add(key);
        return true;
    });
    const begins = (item: Found) => item.label.toLowerCase().startsWith(text);
    return [...found.filter(begins), ...found.filter(item => !begins(item))].slice(0, MOST);
}
