// What the form shows of a configuration: which fields there are, and of what kind.
import type { Kind, ManifestState, ManifestView, Setting } from '../../api/types';
import { lookUp, type Path, routesOf, setInCode } from './edits';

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
export const allInCode = (live: ManifestState, name: string) =>
    setInCode(live.code_only, 'deployments', name, 'config').some(item => item.path.length === 3);

/** The configuration of a Deployment of `view`, one row for each field. */
export function settingsOf(
    live: ManifestState, view: ManifestView, name: string, overriding: string[],
): SettingRow[] {
    const { agent, config = {}, configRefs = {} } = lookUp(view.deployments, name) ?? {};
    const inCode = setInCode(live.code_only, 'deployments', name, 'config')
        .filter(item => item.path.length > 3);
    const kinds = allInCode(live, name) ? {} : lookUp(live.agents, String(agent))?.config ?? {};
    const fields = new Set([...Object.keys(configRefs), ...Object.keys(config),
        ...Object.keys(kinds), ...inCode.map(item => item.path[3]!)]);
    return [...fields].map((field): SettingRow => {
        const reference = lookUp(configRefs, field);
        if (reference) {
            const [map, key] = [String(reference.configMap), String(reference.key ?? field)];
            const value = lookUp(lookUp(view.configMaps, map), key);
            return { is: 'reference', field, source: `${map}.${key}`, value };
        }
        const value = lookUp(config, field);
        const kind = lookUp(kinds, field) ?? null;
        const code = value ? undefined : inCode.find(item => item.path[3] === field);
        if (code && !overriding.includes(keyOf(['deployments', name, 'config', field]))) {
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

/** Whether the form of `view` still has the field that goes by `key`. */
export function exists(live: ManifestState, view: ManifestView, key: string): boolean {
    const [section, name = '', part, field] = (JSON.parse(key) as Path).map(String);
    if (section === 'configMaps') {
        return lookUp(lookUp(view.configMaps, name), part ?? '') !== undefined;
    }
    if (section === 'deployments') {
        if (!lookUp(view.deployments, name)) return false;
        return part !== 'config' || settingsOf(live, view, name, []).some(
            row => row.field === field && row.is !== 'reference');
    }
    if (section === 'gateway') return routesOf(view).some(route => String(route?.path) === part);
    return true;
}
