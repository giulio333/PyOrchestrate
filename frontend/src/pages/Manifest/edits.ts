// The edits a form sends, one value at a time and each as the text it is: a JSON
// number would turn 10.0 into 10. Each is made on the view that the edit before it
// left, and says so when what it changes is gone.
import type {
    AgentClass, CodeOnly, Kind, ManifestView, RouteView, Setting,
} from '../../api/types';

export type Path = (string | number)[];
export type Edit =
    | { op: 'set'; path: Path; text: string }
    | { op: 'set'; path: Path; string: string }
    | { op: 'set'; path: Path; strings: string[] }
    | { op: 'remove'; path: Path };
/** Makes the edits on the view there is when their turn comes. */
export type Build = (view: ManifestView) => Edit[];

export const setText = (path: Path, text: string): Edit => ({ op: 'set', path, text });
export const setString = (path: Path, string: string): Edit => ({ op: 'set', path, string });
export const remove = (path: Path): Edit => ({ op: 'remove', path });

/** Of its own: `constructor` may be a name too. */
export const lookUp = <T>(record: Record<string, T> | undefined, name: string): T | undefined =>
    (record && Object.hasOwn(record, name) ? record[name] : undefined);

// ---------------------------------------------------------------- values

/** Text that YAML reads as something else than a string, and is meant to be. */
export const isData = (text: string) =>
    /^(-?\d+(\.\d+)?([eE][+-]?\d+)?|true|false|null|\[[^]*\]|\{[^]*\})$/.test(text.trim());

/** `kind` is the type the agent declares, null where nobody declares one. */
export function editFor(
    path: Path, kind: Kind | null, current: Setting | undefined, value: string,
): Edit {
    const number = kind === 'float' || kind === 'integer';
    const wasString = !number && current !== undefined && 'string' in current;
    if (kind === 'string' || wasString || !isData(value)) {
        // As YAML, `#ff0000` would be empty and `a: b` a mapping. An open bracket is
        // more likely a list to finish than a text.
        const text = !kind || kind === 'string' || !/^\s*[[{]/.test(value);
        return text ? setString(path, value) : setText(path, value);
    }
    const wasFloat = kind === 'float' || (!kind && current !== undefined && 'text' in current
        && /^-?\d+(\.\d+|[eE])/.test(current.text));
    const whole = /^-?\d+$/.test(value.trim());
    return setText(path, wasFloat && whole ? `${value.trim()}.0` : value);
}

/** An emptied field goes back to the default of the class; a ConfigMap has none. */
export function valueEdits(
    path: Path, kind: Kind | null, current: Setting | undefined, value: string,
): Edit[] {
    if (value === '' && !(current && !kind)) return [remove(path)];
    return [editFor(path, kind, current, value)];
}

/** Anything else than a number is sent as text, for the server to name the problem. */
export const number = (path: Path, value: string) =>
    (isData(value) ? setText(path, value) : setString(path, value));

export type ReadAs = 'text' | 'data';

export const newValue = (path: Path, value: string, as: ReadAs) =>
    (as === 'data' ? setText(path, value) : setString(path, value));

// ---------------------------------------------------------------- Deployments

const inDeployment = (name: string, ...rest: Path): Path => ['deployments', name, ...rest];

function deploymentOf(view: ManifestView, name: string) {
    const item = lookUp(view.deployments, name);
    if (!item) throw new Error(`the Deployment ${name} is no longer there`);
    return item;
}

/** In place of a reference, the value it had. */
export const replaceReference = (name: string, field: string, value: Setting): Edit[] => [
    remove(inDeployment(name, 'configRefs', field)),
    { op: 'set', path: inDeployment(name, 'config', field), ...value },
];

export const takeFrom = (name: string, field: string, map: string, key: string): Build => view => {
    const target = inDeployment(name, 'configRefs', field);
    const { config } = deploymentOf(view, name);
    return [
        ...(lookUp(config, field) ? [remove(inDeployment(name, 'config', field))] : []),
        setString([...target, 'configMap'], map),
        ...(key === field ? [] : [setString([...target, 'key'], key)]),
    ];
};

/** The settings the other class does not have would make the draft invalid. */
export const changeAgent = (
    name: string, agent: string, agents: Record<string, AgentClass>,
): Build => view => {
    const item = deploymentOf(view, name);
    const kept = lookUp(agents, agent)?.config;
    const dropped = (['config', 'configRefs'] as const).flatMap(part =>
        Object.keys(item[part] ?? {}).filter(field => lookUp(kept, field) === undefined)
            .map(field => remove(inDeployment(name, part, field))));
    return [setString(inDeployment(name, 'agent'), agent), ...dropped];
};

// ---------------------------------------------------------------- Services and Routes

export const routesOf = (view: ManifestView): RouteView[] => view.gateway?.routes ?? [];

/** What only the code sets under `path`. */
export const setInCode = (codeOnly: CodeOnly[], ...path: string[]) =>
    codeOnly.filter(item => path.every((part, i) => item.path[i] === part));

/** `build` gets where the Route is now: an earlier edit may have moved it. */
export const routeEdit = (
    address: string, build: (place: Path, route: RouteView) => Edit[],
): Build => view => {
    const routes = routesOf(view);
    const index = routes.findIndex(route => String(route?.path) === address);
    if (index < 0) throw new Error(`the Route ${address} is no longer there`);
    return build(['gateway', 'routes', index], routes[index]!);
};

export function removeRoutes(
    view: ManifestView, codeOnly: CodeOnly[], unwanted: (route: RouteView) => boolean,
): Edit[] {
    const routes = routesOf(view);
    const indexes = [...routes.keys()].filter(index => unwanted(routes[index]!));
    // Without any Route left the section is not valid; those made in code stay.
    if (indexes.length && indexes.length === routes.length
        && setInCode(codeOnly, 'gateway', 'routes').length) {
        return [remove(['gateway'])];
    }
    return indexes.reverse().map(index => remove(['gateway', 'routes', index]));
}

/** Users first: a Service without its Deployment would make the draft invalid. */
export const removeServices = (
    view: ManifestView, codeOnly: CodeOnly[], names: string[],
): Edit[] => [
    ...removeRoutes(view, codeOnly, route => names.includes(String(route?.service))),
    ...names.map(name => remove(['services', name])),
];

export const removeDeployment = (name: string, codeOnly: CodeOnly[]): Build => view => {
    const users = Object.entries(view.services ?? {})
        .filter(([, service]) => service.workload === name).map(([service]) => service);
    return [...removeServices(view, codeOnly, users), remove(inDeployment(name))];
};

export const addRoute = (address: string, service: string): Build => view => {
    const place = ['gateway', 'routes', routesOf(view).length];
    return [setString([...place, 'path'], address), setString([...place, 'service'], service),
        { op: 'set', path: [...place, 'capabilities'], strings: [] }];
};

// ---------------------------------------------------------------- differences

export interface Difference {
    /** A Route goes by its address, not by its position. */
    path: string[];
    before?: string;
    after?: string;
}

type Values = Map<string, { path: string[]; value: string }>;

/** Quoted when it would pass for a value of another type, or for none. */
export const quoted = (text: string) => (isData(text) || text === '' ? JSON.stringify(text) : text);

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

/** Left behind by the last setting removed: the same as if it was not there. */
const saysNothing = ([section, , part, ...more]: string[]) => section === 'deployments'
    && (part === 'config' || part === 'configRefs') && !more.length;

function flatten(value: unknown, path: string[] = [], found: Values = new Map()): Values {
    const leaf = leafOf(value);
    if (leaf !== null) return found.set(JSON.stringify(path), { path, value: leaf });
    if (Array.isArray(value)) {
        value.forEach((item: { path?: unknown } | null, index) =>
            flatten(item, [...path, String(item?.path || index)], found));
        return found;
    }
    const entries = Object.entries(value as object);
    if (path.length && !entries.length && !saysNothing(path)) {
        found.set(JSON.stringify(path), { path, value: 'empty' });
    }
    for (const [key, item] of entries) flatten(item, [...path, key], found);
    return found;
}

export function differences(before: ManifestView, after: ManifestView): Difference[] {
    const old = flatten(before);
    const now = flatten(after);
    const found: Difference[] = [];
    for (const [key, { path, value }] of now) {
        const was = old.get(key)?.value;
        if (was !== value) found.push({ path, before: was, after: value });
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
