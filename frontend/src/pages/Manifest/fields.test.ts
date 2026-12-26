import { describe, expect, test } from 'vitest';
import { manifest, VIEW, viewWith } from './fake';
import { capabilitiesOf, exists, keyOf, settingsOf, sourcesOf } from './fields';
import { matched, NO_ROUTES } from './routeIds';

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

test('the capabilities of a Route are those of its agent, and those chosen', () => {
    const [app, news] = VIEW.gateway!.routes!;
    // `reset` has side effects: no manifest can offer it.
    expect(capabilitiesOf(LIVE, VIEW, app!)).toEqual({ chosen: ['status'], names: ['status'] });
    expect(capabilitiesOf(LIVE, VIEW, news!).names).toEqual(['read', 'list']);
});

const LIMIT = ['deployments', 'collector', 'config', 'limit'];

test.each<[(string | number)[], boolean]>([
    [['configMaps', 'site', 'limit'], true],
    [['configMaps', 'site', 'gone'], false],
    [['configMaps', 'gone', 'limit'], false],
    [['deployments', 'collector', 'replicas'], true],
    [['deployments', 'collector', 'agent'], true],
    [['deployments', 'constructor', 'replicas'], false],
    [['deployments', 'collector', 'config', 'interval'], true],
    [['deployments', 'collector', 'config', 'gone'], false],
    // Now a reference: there is no value to type.
    [['deployments', 'collector', 'config', 'source'], false],
    // Set in code, it has a control only once it is taken over.
    [LIMIT, false],
    [['deployments', 'collector', 'configRefs', 'interval'], true],
    [['deployments', 'collector', 'configRefs', 'source'], false],
    [['deployments', 'collector', 'configRefs', 'limit'], false],
    [['services', 'app', 'workload'], true],
    [['services', 'gone', 'workload'], false],
    [['services', 'constructor', 'workload'], false],
    [['gateway', 'routes', 2, 'path'], true],
    [['gateway', 'routes', 3, 'path'], false],
    [['gateway', 'routes', 2, 'capabilities', 'list'], true],
    [['gateway', 'routes', 2, 'capabilities', 'status'], false],
    [['orchestrator', 'maxWorkers'], true],
    [['something', 'else'], false],
])('whether %j has a control', (path, expected) => {
    const { known } = matched(NO_ROUTES, VIEW);
    expect(exists({ live: LIVE, view: VIEW, known, overriding: [] }, keyOf(path))).toBe(expected);
});

test('what is taken over from the code has a control', () => {
    const form = { live: LIVE, view: VIEW, known: [], overriding: [keyOf(LIMIT)] };
    expect(exists(form, keyOf(LIMIT))).toBe(true);
});

test.each<[string[], boolean]>([
    [['nightly', 'agent'], true],
    [['nightly', 'maxAttempts'], true],
    [['nightly', 'start'], true],
    [['nightly', 'config', 'interval'], true],
    [['nightly', 'config', 'source'], false],
    [['nightly', 'configRefs', 'interval'], true],
    [['nightly', 'configRefs', 'gone'], false],
    [['collector', 'agent'], false],
])('whether the form has %j of a Job', (path, expected) => {
    const view = viewWith(each => {
        each.jobs = { nightly: { agent: 'Collector', configRefs: { source: { configMap: 'site' } } } };
    });
    const form = { live: LIVE, view, known: [], overriding: [] };
    expect(exists(form, keyOf(['jobs', ...path]))).toBe(expected);
});
