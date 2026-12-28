// What the form shows of a configuration: which fields there are, and of what kind.
import type {
    Kind, ManifestState, ManifestView, RouteView, Setting, SettingsView,
} from '../../api/types';
import { lookUp, type Path, referred, routesOf, setInCode, type Workloads } from './edits';
import type { Known } from './routeIds';

export type SettingRow =
    | { is: 'reference'; field: string; source: string; value?: Setting }
    /** `replaceable` when a manifest could set it too. */
    | { is: 'code'; field: string; text: string | null; replaceable: boolean }
    | {
        is: 'value'; field: string; kind: Kind | null; value?: Setting;
        /** The code sets it as well, and has its way again without this value. */
        inCode: boolean;
    };

/** What a field goes by, among what is refused or taken over from the code. */
export const keyOf = (path: Path) => JSON.stringify(path);

export const textOf = (value: Setting | undefined) => {
    if (!value) return '';
    return 'string' in value ? value.string : value.text;
};

/** The whole configuration is set in code: no field of it can take a value. */
export const allInCode = (
    live: ManifestState, name: string, section: Workloads = 'deployments',
) => setInCode(live.code_only, section, name, 'config').some(item => item.path.length === 3);

/** The configuration of a workload of `view`, one row for each field. */
export function settingsOf(
    live: ManifestState, view: ManifestView, name: string, overriding: string[],
    section: Workloads = 'deployments',
): SettingRow[] {
    const { agent, config = {}, configRefs = {} } = lookUp(view[section], name) ?? {};
    const inCode = setInCode(live.code_only, section, name, 'config')
        .filter(item => item.path.length > 3);
    const kinds = allInCode(live, name, section) ? {} : lookUp(live.agents, String(agent))?.config ?? {};
    const fields = new Set([...Object.keys(configRefs), ...Object.keys(config),
        ...Object.keys(kinds), ...inCode.map(item => item.path[3]!)]);
    return [...fields].map((field): SettingRow => {
        const reference = referred(view, name, field, section);
        if (reference) return { is: 'reference', field, ...reference };
        const value = lookUp(config, field);
        const kind = lookUp(kinds, field) ?? null;
        const code = value ? undefined : inCode.find(item => item.path[3] === field);
        if (code && !overriding.includes(keyOf([section, name, 'config', field]))) {
            return { is: 'code', field, text: code.text, replaceable: kind !== null };
        }
        return { is: 'value', field, kind, value, inCode: code !== undefined };
    });
}

export interface Source { map: string; key: string }

/** Every value a field can be taken from. */
export const sourcesOf = (view: ManifestView): Source[] =>
    Object.entries(view.configMaps ?? {}).flatMap(([map, values]) =>
        Object.keys(values).map(key => ({ map, key })));

/** Whether the value of a field can be taken from a ConfigMap instead. */
export const canTake = (view: ManifestView, row: SettingRow) =>
    row.is === 'value' && row.kind !== null && !row.inCode && sourcesOf(view).length > 0;

/** Those without side effects that the agent of the Service has, and those chosen. */
export function capabilitiesOf(live: ManifestState, view: ManifestView, route: RouteView) {
    const workload = lookUp(view.services, String(route.service))?.workload;
    const agent = lookUp(view.deployments, String(workload))?.agent;
    const declared = Object.entries(lookUp(live.agents, String(agent))?.capabilities ?? {})
        .filter(([, effects]) => !effects).map(([name]) => name);
    const chosen = (route.capabilities ?? []).map(String);
    return { chosen, names: [...new Set([...declared, ...chosen])] };
}

/** What a workload depends on, and what it could: any other one of the manifest. */
export function dependenciesOf(
    live: ManifestState, view: ManifestView, section: Workloads, name: string,
) {
    const of = (each: ManifestView) => {
        const item = lookUp<SettingsView>(each[section], name);
        return item && (item.dependsOn ?? []).map(String);
    };
    const [chosen, was] = [of(view) ?? [], of(live.view)];
    const manifest = [view.deployments, view.jobs].flatMap(each => Object.keys(each ?? {}));
    const unique = (...names: string[]) => [...new Set(names)].filter(other => other !== name);
    return {
        chosen, was,
        // Those that only the program applied come last, if one is named already.
        names: unique(...manifest, ...was ?? [], ...chosen),
        order: unique(...was ?? [], ...chosen, ...manifest),
    };
}

/** All that says which controls the form has. */
export interface FormOf {
    live: ManifestState;
    view: ManifestView;
    known: Known[];
    overriding: string[];
}

/**
 * Whether the form has the control that goes by `key`. Of one it does not have, an
 * edit would bring back what is gone, and a refusal could not be put right.
 */
export function exists({ live, view, known, overriding }: FormOf, key: string): boolean {
    const [section, name, part, field] = JSON.parse(key) as Path;
    const [of, item] = [String(name), String(field)];
    if (section === 'orchestrator') return true;
    if (section === 'services') return lookUp(view.services, of) !== undefined;
    if (section === 'configMaps') {
        return lookUp(lookUp(view.configMaps, of), String(part)) !== undefined;
    }
    if (section === 'gateway') {
        const route = routesOf(view)[known.findIndex(({ id }) => id === part)];
        if (!route || field !== 'capabilities') return route !== undefined;
        const [name] = (JSON.parse(key) as Path).slice(4);
        return capabilitiesOf(live, view, route).names.includes(String(name));
    }
    if (section !== 'deployments' && section !== 'jobs') return false;
    if (!lookUp<unknown>(view[section], of)) return false;
    if (part === 'dependsOn') return dependenciesOf(live, view, section, of).names.includes(item);
    if (part !== 'config' && part !== 'configRefs') return true;
    const row = settingsOf(live, view, of, overriding, section)
        .find(each => each.field === item);
    return row !== undefined && (part === 'config' ? row.is === 'value' : canTake(view, row));
}
