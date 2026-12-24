import { describe, expect, test } from 'vitest';
import { manifest, VIEW, viewWith } from './fake';
import { exists, keyOf, settingsOf, sourcesOf } from './fields';

const LIVE = manifest({
    code_only: [
        { path: ['deployments', 'collector', 'config', 'folder'], text: null },
        { path: ['deployments', 'collector', 'config', 'limit'], text: '5' },
        { path: ['deployments', 'publisher', 'config'], text: null },
    ],
});
const of = (name: string, view = VIEW, overriding: string[] = []) =>
    settingsOf(LIVE, view, name, overriding);

describe('the settings of a Deployment', () => {
    test('a reference, a value, and what is set in code', () => {
        expect(of('collector')).toEqual([
            { is: 'reference', field: 'source', source: 'site.source', value: { string: 'floor-2' } },
            { is: 'value', field: 'interval', kind: 'float', value: { text: '1.0' }, inCode: false },
            { is: 'code', field: 'limit', text: '5', replaceable: true },
            // The class does not declare it: no manifest can set it.
            { is: 'code', field: 'folder', text: null, replaceable: false },
        ]);
    });

    test('one set in code can be taken over, and is still known to be there', () => {
        const key = keyOf(['deployments', 'collector', 'config', 'limit']);
        expect(of('collector', VIEW, [key])).toContainEqual(
            { is: 'value', field: 'limit', kind: 'yaml', value: undefined, inCode: true });
        const set = viewWith(view => {
            view.deployments.collector!.config!.limit = { text: '7' };
        });
        expect(of('collector', set)).toContainEqual(
            { is: 'value', field: 'limit', kind: 'yaml', value: { text: '7' }, inCode: false });
    });

    test('a whole configuration set in code takes no value', () => {
        expect(of('publisher')).toEqual([]);
    });

    test('odd content is shown as it is', () => {
        const odd = viewWith(view => {
            view.deployments.odd = {
                agent: 'constructor', config: { a: { string: 'x' } },
                configRefs: { b: {}, c: { configMap: 'gone', key: 'k' } },
            };
        });
        expect(of('odd', odd)).toEqual([
            { is: 'reference', field: 'b', source: 'undefined.b', value: undefined },
            { is: 'reference', field: 'c', source: 'gone.k', value: undefined },
            { is: 'value', field: 'a', kind: null, value: { string: 'x' }, inCode: false },
        ]);
    });
});

test('every value of a ConfigMap can be taken', () => {
    expect(sourcesOf(VIEW)).toEqual([
        { map: 'site', key: 'source' }, { map: 'site', key: 'limit' }]);
    expect(sourcesOf({})).toEqual([]);
});

test.each<[(string | number)[], boolean]>([
    [['configMaps', 'site', 'limit'], true],
    [['configMaps', 'site', 'gone'], false],
    [['configMaps', 'gone', 'limit'], false],
    [['deployments', 'collector', 'replicas'], true],
    [['deployments', 'constructor', 'replicas'], false],
    [['deployments', 'collector', 'config', 'interval'], true],
    [['deployments', 'collector', 'config', 'limit'], true],
    [['deployments', 'collector', 'config', 'gone'], false],
    // Now a reference: there is no value to type.
    [['deployments', 'collector', 'config', 'source'], false],
    [['gateway', 'routes', '/news', 'path'], true],
    [['gateway', 'routes', '/gone', 'path'], false],
    [['orchestrator', 'maxWorkers'], true],
])('whether %j has a field', (path, expected) => {
    expect(exists(LIVE, VIEW, keyOf(path))).toBe(expected);
});
