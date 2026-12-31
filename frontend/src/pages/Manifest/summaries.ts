// What the line of a resource says of it: enough to read the page without opening
// anything. It is read in the draft, and has only what the manifest writes: what comes
// from the class or from the code is in the form.
import type {
    DeploymentView, JobView, RouteView, Setting, SettingsView,
} from '../../api/types';
import { textOf } from './fields';

export interface Summary {
    what: string;
    /** What it is given, which matters less. */
    given: string;
}

// The values after a longer one could not be read, and all of it is said aloud.
const LONGEST = 60;

function inShort(value: Setting): string {
    const text = textOf(value).replace(/\s+/g, ' ').trim();
    return (text.length > LONGEST ? `${text.slice(0, LONGEST)}…` : text) || 'empty';
}

const valuesIn = (values: Record<string, Setting> = {}) =>
    Object.entries(values).map(([name, value]) => `${name} ${inShort(value)}`);

function settingsIn({ config, configRefs = {}, dependsOn = [] }: SettingsView): string[] {
    return [
        ...valuesIn(config),
        ...Object.entries(configRefs).map(([field, { configMap, key = field }]) =>
            `${field} from ConfigMap ${configMap}${key === field ? '' : `.${key}`}`),
        // Last, for its names not to be taken for more values.
        ...(dependsOn.length ? [`depends on ${dependsOn.join(', ')}`] : []),
    ];
}

/** The replicas may be missing in what is written in the YAML, until a preview asks for them. */
export const ofDeployment = ({ agent, replicas, ...item }: DeploymentView): Summary => ({
    what: replicas === undefined ? String(agent) : `${agent} ×${replicas}`,
    given: settingsIn(item).join(', '),
});

/** What is running always writes how it starts and its attempts: only another choice is told. */
export const ofJob = ({ start = 'auto', maxAttempts = 1, ...item }: JobView): Summary => ({
    what: String(item.agent),
    given: [
        ...(start === 'auto' ? [] : [`start ${start}`]),
        ...(maxAttempts === 1 ? [] : [`attempts ${maxAttempts}`]),
        ...settingsIn(item),
    ].join(', '),
});

export const ofConfigMap = (values: Record<string, Setting>): Summary =>
    ({ what: valuesIn(values).join(', ') || 'No values', given: '' });

export const ofService = ({ workload }: { workload?: unknown }): Summary =>
    ({ what: String(workload), given: '' });

export const ofRoute = ({ service, capabilities = [] }: RouteView): Summary => ({
    what: String(service),
    given: capabilities.map(name => `${name}()`).join(', ') || 'no capabilities',
});
