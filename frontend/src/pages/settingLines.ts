// The settings of a workload, as the manifest of what is running has them.
import type { Setting, SettingSource, SettingsView } from '../api/types';

export interface SettingLine {
    label: string;
    value: string;
    /** The ConfigMap the value comes from. */
    map?: string;
}

/** As the text it is given in: a JSON number would turn 10.0 into 10. */
const textOf = (setting: Setting | undefined) => {
    if (!setting) return 'Not found';
    return 'string' in setting ? setting.string : setting.text.trim();
};

/** null when the section has nothing of that name. */
export function settingsOf(
    { view, code_only }: SettingSource, name: string, section: 'deployments' | 'jobs',
): SettingLine[] | null {
    const items: Record<string, SettingsView> = view[section] ?? {};
    if (!Object.hasOwn(items, name)) return null;
    const { agent, config = {}, configRefs = {} } = items[name]!;
    const set = Object.entries(config).map(([label, value]) => ({ label, value: textOf(value) }));
    const taken = Object.entries(configRefs).map(([label, { configMap, key = label }]) => (
        { label, value: textOf(view.configMaps?.[String(configMap)]?.[String(key)]),
            map: String(configMap) }));
    const inCode = code_only
        .filter(({ path }) => path[0] === section && path[1] === name && path.length > 2)
        .map(({ path, text }) => ({ label: path.at(-1)!, value: text ?? 'Set in code' }));
    return [{ label: 'Agent', value: String(agent) }, ...set, ...taken, ...inCode];
}
