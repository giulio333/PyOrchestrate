// A running configuration, for the unit tests.
import type { ManifestState, ManifestView, NamedJob } from '../../api/types';

export const VIEW: ManifestView = {
    orchestrator: { maxWorkers: 3 },
    configMaps: { site: { source: { string: 'floor-2' }, limit: { text: '10.0' } } },
    deployments: {
        collector: {
            agent: 'Collector', replicas: 1, config: { interval: { text: '1.0' } },
            configRefs: { source: { configMap: 'site' } },
        },
        publisher: { agent: 'Publisher', replicas: 1 },
    },
    services: { app: { workload: 'collector' }, news: { workload: 'publisher' } },
    gateway: {
        routes: [
            { path: '/capacity', service: 'app', capabilities: ['status'] },
            { path: '/news', service: 'news', capabilities: ['read', 'list'] },
        ],
    },
};

/** `VIEW`, with whatever `change` does to a copy of it. */
export function viewWith(change: (view: Required<ManifestView>) => void): ManifestView {
    const view = structuredClone(VIEW) as Required<ManifestView>;
    change(view);
    return view;
}

export function manifest(changes: Partial<ManifestState> = {}): ManifestState {
    return {
        instance: 'one', generation: 4, yaml: 'live', view: VIEW,
        agents: {
            Collector: {
                config: { interval: 'float', source: 'string', limit: 'yaml' },
                capabilities: { status: false, reset: true },
            },
            Publisher: { config: { topic: 'string' }, capabilities: { read: false } },
        },
        code_only: [], gateway: { port: 8001 }, can_apply: true, read_only: null, ...changes,
    };
}

/** A Job that only the program applied, as it is read by name. */
export function named(name: string, changes: Partial<NamedJob> = {}): NamedJob {
    return {
        name, version: 'n.1', managed: false,
        view: {
            agent: 'Export', config: { ratio: { text: '10.0' }, url: { string: '5' } },
            configRefs: { source: { configMap: 'site', key: 'limit' } },
            maxAttempts: 2, start: 'manual',
        },
        code_only: [{ path: ['jobs', name, 'config', 'folder'], text: '"/y"' }],
        // Of a class that nothing else runs.
        agents: {
            ...manifest().agents,
            Export: { config: { ratio: 'float', url: 'string', source: 'yaml' }, capabilities: {} },
        },
        ...changes,
    };
}
