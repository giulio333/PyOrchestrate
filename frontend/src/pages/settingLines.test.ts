import { describe, expect, test } from 'vitest';
import type { ManifestState } from '../api/types';
import { settingsOf } from './settingLines';

const SOURCE: Pick<ManifestState, 'view' | 'code_only'> = {
    view: {
        configMaps: { site: { url: { string: 'right' }, empty: { string: '' } } },
        deployments: { app: { agent: 'Server', replicas: 1, config: { size: { text: '10.0' } } } },
        jobs: {
            download: {
                agent: 'Download', maxAttempts: 3, start: 'manual',
                config: { ratio: { text: '1.0' } },
                configRefs: {
                    url: { configMap: 'site' }, note: { configMap: 'site', key: 'empty' },
                    lost: { configMap: 'site' }, gone: { configMap: 'none', key: 'url' },
                },
            },
        },
    },
    code_only: [
        { path: ['jobs', 'download', 'config', 'folder'], text: '"/data"' },
        { path: ['jobs', 'download', 'plugin'], text: null },
        { path: ['deployments', 'download', 'config', 'other'], text: '1' },
    ],
};

describe('the settings on the page of a workload', () => {
    test('of a Job are those of a Deployment, and what is lost is said', () => {
        expect(settingsOf(SOURCE, 'download', 'jobs')).toEqual([
            { label: 'Agent', value: 'Download' },
            { label: 'ratio', value: '1.0' },
            { label: 'url', value: 'right', map: 'site' },
            { label: 'note', value: '', map: 'site' },
            // The next run has no value for them.
            { label: 'lost', value: 'Not found', map: 'site' },
            { label: 'gone', value: 'Not found', map: 'none' },
            { label: 'folder', value: '"/data"' },
            { label: 'plugin', value: 'Set in code' },
        ]);
    });

    test('are not mistaken for what JavaScript has under a name', () => {
        const view = { configMaps: {}, jobs: { a: { agent: 'A', configRefs: {
            x: { configMap: 'constructor', key: 'name' } } } } };
        expect(settingsOf({ view, code_only: [] }, 'a', 'jobs')![1])
            .toEqual({ label: 'x', value: 'Not found', map: 'constructor' });
    });

    test('are looked for in one section only', () => {
        expect(settingsOf(SOURCE, 'app', 'deployments'))
            .toEqual([{ label: 'Agent', value: 'Server' }, { label: 'size', value: '10.0' }]);
        expect(settingsOf(SOURCE, 'app', 'jobs')).toBeNull();
        expect(settingsOf(SOURCE, 'constructor', 'jobs')).toBeNull();
    });
});
