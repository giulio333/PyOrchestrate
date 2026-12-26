import { describe, expect, test } from 'vitest';
import type { ManifestView } from '../../api/types';
import { compare } from './differences';
import { VIEW, viewWith } from './fake';

describe('compare', () => {
    test('nothing differs', () => expect(compare(VIEW, structuredClone(VIEW))).toEqual([]));

    test('values are told from and to, without arrows', () => {
        const after = viewWith(view => {
            view.deployments.collector!.config!.interval = { text: '0.5' };
            view.deployments.collector!.replicas = 3;
            view.gateway.routes![1]!.capabilities = ['read'];
        });
        expect(compare(VIEW, after)).toEqual([
            'deployments.collector.replicas, from 1 to 3',
            'deployments.collector.config.interval, from 1.0 to 0.5',
            'gateway.routes./news.capabilities, from read, list to read',
        ]);
    });

    test('added and removed', () => {
        const after = viewWith(view => {
            delete view.services.news;
            view.configMaps.extra = {};
            view.configMaps.site!.note = { string: 'a' };
        });
        expect(compare(VIEW, after)).toEqual([
            'configMaps.site.note, added, a', 'configMaps.extra, added, empty',
            'services.news.workload, removed',
        ]);
    });

    test('an empty configuration of a Job says nothing', () => {
        const as = (item: object) =>
            viewWith(view => { view.jobs = { nightly: { agent: 'Collector', ...item } }; });
        expect(compare(as({}), as({ config: {}, configRefs: {} }))).toEqual([]);
        expect(compare(as({ config: { limit: { text: '10' } } }),
            as({ config: { limit: { text: '10.0' } } })))
            .toEqual(['jobs.nightly.config.limit, from 10 to 10.0']);
    });

    test('a text that would pass for a value is quoted, so that they differ', () => {
        const as = (setting: { text: string } | { string: string }) =>
            viewWith(view => { view.configMaps.site!.limit = setting; });
        expect(compare(as({ text: '10' }), as({ string: '10' })))
            .toEqual(['configMaps.site.limit, from 10 to "10"']);
        expect(compare(as({ text: '10.0' }), as({ text: '10' })))
            .toEqual(['configMaps.site.limit, from 10.0 to 10']);
    });

    // Each on a text of a ConfigMap, where `5` was a text too.
    test.each([['5', '"5"'], ['true', '"true"'], ['', '""'], ['a', '"a"']])(
        'a text %j that is given quotes differs', (from, to) => {
            const as = (string: string) =>
                viewWith(view => { view.configMaps.site!.source = { string }; });
            const [line, ...more] = compare(as(from), as(to));
            expect(more).toEqual([]);
            expect(line).toMatch(/^configMaps\.site\.source, from (.*) to (?!\1$).+$/);
        });

    test('a value of another type differs, however it is written', () => {
        const as = (setting: { text: string } | { string: string }) =>
            viewWith(view => { view.configMaps.site!.limit = setting; });
        expect(compare(as({ text: '.inf' }), as({ string: '.inf' }))).toHaveLength(1);
        const calls = (...capabilities: unknown[]) =>
            viewWith(view => { view.gateway.routes![0]!.capabilities = capabilities; });
        expect(compare(calls('a, b'), calls('a', 'b'))).toHaveLength(1);
    });

    test('what is empty has a word', () => {
        const after = viewWith(view => {
            view.gateway.routes![0]!.capabilities = [];
            view.configMaps.site!.source = { string: '' };
        });
        expect(compare(VIEW, after)).toEqual([
            'configMaps.site.source, from floor-2 to ""',
            'gateway.routes./capacity.capabilities, from status to none',
        ]);
    });

    test('a Deployment without settings may say so or not', () => {
        const after = viewWith(view => { view.deployments.publisher!.config = {}; });
        expect(compare(VIEW, after)).toEqual([]);
        // A ConfigMap without values is there all the same.
        expect(compare(VIEW, viewWith(view => { view.configMaps.config = {}; })))
            .toEqual(['configMaps.config, added, empty']);
    });

    test('a section left empty is the same as none', () => {
        const bare: ManifestView = { deployments: VIEW.deployments };
        for (const section of ['services', 'configMaps', 'orchestrator', 'gateway']) {
            expect(compare(bare, { ...bare, [section]: {} })).toEqual([]);
            expect(compare({ ...bare, [section]: {} }, bare)).toEqual([]);
        }
    });

    test('names with dots are not mixed up', () => {
        const before = { configMaps: { 'a.b': { c: { text: '1' } }, a: { 'b.c': { text: '2' } } } };
        const after = { configMaps: { 'a.b': { c: { text: '3' } }, a: { 'b.c': { text: '2' } } } };
        expect(compare(before, after)).toEqual(['configMaps.a.b.c, from 1 to 3']);
    });

    test('odd content is compared all the same', () => {
        const odd = viewWith(view => {
            view.gateway.routes = [{ capabilities: [null] }, null as never];
            view.deployments.collector!.replicas = { a: null };
        });
        expect(compare(VIEW, odd).length).toBeGreaterThan(0);
        expect(compare(odd, structuredClone(odd))).toEqual([]);
    });
});
