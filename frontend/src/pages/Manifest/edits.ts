// The edits a form sends, one value at a time and each as the text it is: a JSON
// number would turn 10.0 into 10. Each is made on the view that the edit before it
// left, and says so when what it changes is gone.
import type {
    AgentClass, CodeOnly, JobDefinition, Kind, ManifestState, ManifestView, RouteView, Setting, SettingsView,
} from '../../api/types';
import type { Known } from './routeIds';

export type Path = (string | number)[];
export type Edit =
    | { op: 'set'; path: Path; text: string }
    | { op: 'set'; path: Path; string: string }
    | { op: 'set'; path: Path; strings: string[] }
    | { op: 'remove'; path: Path };
/** Makes the edits on the view there is when their turn comes, whose Routes are `known`. */
export type Build = (view: ManifestView, known: Known[]) => Edit[];

/** The value cannot be taken as things are: it stays where it is, to be corrected. */
export class Refused extends Error {}

export const setText = (path: Path, text: string): Edit => ({ op: 'set', path, text });
export const setString = (path: Path, string: string): Edit => ({ op: 'set', path, string });
export const remove = (path: Path): Edit => ({ op: 'remove', path });

/** Of its own: `constructor` may be a name too. */
export const lookUp = <T>(record: Record<string, T> | undefined, name: string): T | undefined =>
    (record && Object.hasOwn(record, name) ? record[name] : undefined);

const settingAt = (view: ManifestView, path: Path) => path.reduce<unknown>(
    (place, part) => lookUp(place as Record<string, unknown> | undefined, String(part)), view,
) as Setting | undefined;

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
export const valueEdits = (path: Path, kind: Kind | null, value: string): Build => view => {
    const current = settingAt(view, path);
    if (value !== '' || (current && !kind)) return [editFor(path, kind, current, value)];
    return current ? [remove(path)] : [];
};

/** Anything else than a number is sent as text, for the server to name the problem. */
export const number = (path: Path, value: string) =>
    (isData(value) ? setText(path, value) : setString(path, value));

export type ReadAs = 'text' | 'data';

export const newValue = (path: Path, value: string, as: ReadAs) =>
    (as === 'data' ? setText(path, value) : setString(path, value));

export const addValue = (map: string, key: string, value: string, as: ReadAs): Build => view => {
    // It would be made anew, with this value alone.
    if (!lookUp(view.configMaps, map)) throw new Error(`the ConfigMap ${map} is no longer there`);
    return [newValue(['configMaps', map, key], value, as)];
};

// ---------------------------------------------------------------- Deployments and Jobs

/** What runs an agent with settings of its own. */
export type Workloads = 'deployments' | 'jobs';

function workloadOf(view: ManifestView, section: Workloads, name: string): SettingsView {
    const item = lookUp<SettingsView>(view[section], name);
    const kind = section === 'jobs' ? 'Job' : 'Deployment';
    if (!item) throw new Error(`the ${kind} ${name} is no longer there`);
    return item;
}

/** The value a reference of `view` stands for, and where it is taken from. */
export function referred(
    view: ManifestView, name: string, field: string, section: Workloads = 'deployments',
) {
    const reference = lookUp(lookUp(view[section], name)?.configRefs, field);
    if (!reference) return undefined;
    const [map, key] = [String(reference.configMap), String(reference.key ?? field)];
    return { source: `${map}.${key}`, value: lookUp(lookUp(view.configMaps, map), key) };
}

/** In place of a reference, the value it has by then. That of a Job may have lost it. */
export const replaceReference = (
    section: Workloads, name: string, field: string,
): Build => view => {
    const reference = referred(view, name, field, section);
    if (!reference || (!reference.value && section !== 'jobs')) {
        throw new Error(`${name} no longer takes ${field} from a ConfigMap`);
    }
    const { value } = reference;
    return [remove([section, name, 'configRefs', field]),
        ...(value ? [{ op: 'set' as const, path: [section, name, 'config', field], ...value }] : [])];
};

export const takeFrom = (
    section: Workloads, name: string, field: string, map: string, key: string,
): Build => view => {
    const target = [section, name, 'configRefs', field];
    const { config } = workloadOf(view, section, name);
    return [
        ...(lookUp(config, field) ? [remove([section, name, 'config', field])] : []),
        setString([...target, 'configMap'], map),
        ...(key === field ? [] : [setString([...target, 'key'], key)]),
    ];
};

/** Emptied, the workload has no description: an empty one is refused. */
export const describeAs = (section: Workloads, name: string, text: string): Build => view => {
    const path = [section, name, 'description'];
    // It would be made anew, with this alone.
    const { description } = workloadOf(view, section, name);
    if (text.trim()) return [setString(path, text)];
    return description === undefined ? [] : [remove(path)];
};

/** The settings the other class does not have would make the draft invalid. */
export const changeAgent = (
    section: Workloads, name: string, agent: string, agents: Record<string, AgentClass>,
): Build => view => {
    const item = workloadOf(view, section, name);
    const kept = lookUp(agents, agent)?.config;
    const dropped = (['config', 'configRefs'] as const).flatMap(part =>
        Object.keys(item[part] ?? {}).filter(field => lookUp(kept, field) === undefined)
            .map(field => remove([section, name, part, field])));
    return [setString([section, name, 'agent'], agent), ...dropped];
};

/** No name is left with an empty list: it would differ from what never had one. */
const setDependencies = (section: Workloads, name: string, names: string[]): Edit => {
    const path = [section, name, 'dependsOn'];
    return names.length ? { op: 'set', path, strings: names } : remove(path);
};

/** `order`: the one to write them in, for what is put back to be no change. */
export const dependOn = (
    section: Workloads, name: string, on: string, wanted: boolean, order: string[],
): Build => view => {
    const now = (workloadOf(view, section, name).dependsOn ?? []).map(String);
    if (now.includes(on) === wanted) return [];
    const names = [...new Set([...order, ...now, on])].filter(other =>
        (other === on ? wanted : now.includes(other)));
    return [setDependencies(section, name, names)];
};

/** Without the one that goes: naming it would make the draft invalid. */
const forget = (view: ManifestView, gone: string): Edit[] =>
    (['deployments', 'jobs'] as const).flatMap(section =>
        Object.entries<SettingsView>(view[section] ?? {}).flatMap(([name, { dependsOn }]) => {
            const names = (dependsOn ?? []).map(String);
            if (name === gone || !names.includes(gone)) return [];
            return [setDependencies(section, name, names.filter(other => other !== gone))];
        }));

/** `stays`: only the manifest lets it go, and the program still has it. */
export const removeJob = (name: string, stays = false): Build => view =>
    (lookUp(view.jobs, name)
        ? [...(stays ? [] : forget(view, name)), remove(['jobs', name])] : []);

/** Emptied, it is the one attempt of the default: what is running always writes it. */
export const jobAttempts = (name: string, text: string): Build => () =>
    [number(['jobs', name, 'maxAttempts'], text || '1')];

/** Puts a Job of the program in the draft as it is, each value with its type. */
export const jobEdits = ({ name, view: job }: JobDefinition): Build => view => {
    if (lookUp(view.jobs, name)) return [];  // The YAML names it by now.
    const at = (...rest: Path): Path => ['jobs', name, ...rest];
    return [
        ...(job.description === undefined
            ? [] : [setString(at('description'), String(job.description))]),
        setString(at('agent'), String(job.agent)),
        ...Object.entries(job.config ?? {}).map(([field, value]): Edit =>
            ({ op: 'set', path: at('config', field), ...value })),
        ...Object.entries(job.configRefs ?? {}).flatMap(([field, { configMap, key }]) => [
            setString(at('configRefs', field, 'configMap'), String(configMap)),
            ...(key === undefined ? [] : [setString(at('configRefs', field, 'key'), String(key))]),
        ]),
        setText(at('maxAttempts'), String(job.maxAttempts)),
        setString(at('start'), String(job.start)),
        ...(job.dependsOn?.length
            ? [{ op: 'set' as const, path: at('dependsOn'), strings: job.dependsOn.map(String) }] : []),
    ];
};

// ---------------------------------------------------------------- Services and Routes

export const routesOf = (view: ManifestView): RouteView[] => view.gateway?.routes ?? [];

/** What only the code sets under `path`. */
export const setInCode = (codeOnly: CodeOnly[], ...path: string[]) =>
    codeOnly.filter(item => path.every((part, i) => item.path[i] === part));

/** `build` gets where the Route is now: an earlier edit may have moved it. */
export const routeEdit = (
    { id, path }: Known, build: (place: Path, route: RouteView) => Edit[],
): Build => (view, known) => {
    const index = known.findIndex(route => route.id === id);
    if (index < 0) throw new Error(`the Route ${path} is no longer there`);
    return build(['gateway', 'routes', index], routesOf(view)[index]!);
};

/** Two of one path could not be told apart by the orchestrator, which refuses them. */
export const renameRoute = (route: Known, path: string): Build => (view, known) => {
    if (known.some(other => other.path === path && other.id !== route.id)) {
        throw new Refused(`${path} already exists`);
    }
    return routeEdit(route, place => [setString([...place, 'path'], path)])(view, known);
};

function removeRoutes(
    view: ManifestView, live: ManifestState,
    unwanted: (route: RouteView, index: number) => boolean,
): Edit[] {
    const routes = routesOf(view);
    const indexes = [...routes.keys()].filter(index => unwanted(routes[index]!, index));
    // Without any Route left the section is not valid. It can go when it only came with
    // the draft, or when others are made in code: those stay.
    if (indexes.length && indexes.length === routes.length
        && (!live.view.gateway || setInCode(live.code_only, 'gateway', 'routes').length)) {
        return [remove(['gateway'])];
    }
    return indexes.reverse().map(index => remove(['gateway', 'routes', index]));
}

export const removeRoute = ({ id }: Known, live: ManifestState): Build => (view, known) =>
    removeRoutes(view, live, (_, index) => known[index]?.id === id);

/** Users first: a Service without its Deployment would make the draft invalid. */
export const removeServices = (
    view: ManifestView, live: ManifestState, names: string[],
): Edit[] => [
    ...removeRoutes(view, live, route => names.includes(String(route?.service))),
    ...names.map(name => remove(['services', name])),
];

export const removeDeployment = (name: string, live: ManifestState): Build => view => {
    const users = Object.entries(view.services ?? {})
        .filter(([, service]) => service.workload === name).map(([service]) => service);
    return [...removeServices(view, live, users), ...forget(view, name),
        remove(['deployments', name])];
};

/** `port` is the one of the gateway: a section without it would ask for the default. */
export const addRoute = (address: string, service: string, port: number): Build => view => {
    const place = ['gateway', 'routes', routesOf(view).length];
    return [...(view.gateway ? [] : [setText(['gateway', 'port'], String(port))]),
        setString([...place, 'path'], address), setString([...place, 'service'], service),
        { op: 'set', path: [...place, 'capabilities'], strings: [] }];
};
