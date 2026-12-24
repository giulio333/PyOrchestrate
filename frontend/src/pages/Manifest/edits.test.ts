import { describe, expect, test } from 'vitest';
import type { CodeOnly } from '../../api/types';
import {
    addRoute, changeAgent, compare, editFor, isData, newValue, removeDeployment, removeRoutes,
    removeServices, routeEdit, takeFrom, replaceReference, valueEdits,
} from './edits';
import { manifest, VIEW, viewWith } from './fake';

const path = ['configMaps', 'site', 'key'];
const text = (value: string) => ({ op: 'set', path, text: value });
const string = (value: string) => ({ op: 'set', path, string: value });

test.each(['5', '-1', '10.0', '1e3', '2.5E-3', 'true', 'null', '[1, 2]', '{a: 1}', ' 7 ', '[1,\n2]'])(
    '%j is data', value => expect(isData(value)).toBe(true));

test.each(['', '#ff0000', 'a: b', '[1, 2', 'True', '1.', '.5', '-', '10.0.1', 'floor-2', '~'])(
    '%j is not data', value => expect(isData(value)).toBe(false));

describe('the edit for what was typed', () => {
    test('a number keeps the way it is written', () => {
        expect(editFor(path, 'float', { text: '1.0' }, '10.0')).toEqual(text('10.0'));
        expect(editFor(path, null, { text: '1.0' }, '10.0')).toEqual(text('10.0'));
    });

    test('a whole number in a float field stays a float', () => {
        expect(editFor(path, 'float', undefined, '5')).toEqual(text('5.0'));
        expect(editFor(path, 'float', { text: '1.0' }, ' 5 ')).toEqual(text('5.0'));
        expect(editFor(path, 'integer', { text: '1' }, '5')).toEqual(text('5'));
    });

    test('without a type, a value that was a float stays one', () => {
        expect(editFor(path, null, { text: '1.0' }, '5')).toEqual(text('5.0'));
        expect(editFor(path, null, { text: '1e3' }, '5')).toEqual(text('5.0'));
        expect(editFor(path, null, { text: '1' }, '5')).toEqual(text('5'));
        expect(editFor(path, 'yaml', { text: '1.0' }, '5')).toEqual(text('5'));
    });

    test('what YAML would read as something else stays a text', () => {
        for (const value of ['#ff0000', 'a: b', '~', '']) {
            expect(editFor(path, null, undefined, value)).toEqual(string(value));
            expect(editFor(path, 'yaml', undefined, value)).toEqual(string(value));
        }
    });

    test('a string field takes everything as text', () => {
        for (const value of ['5', 'true', '[1, 2]', '[1, 2']) {
            expect(editFor(path, 'string', undefined, value)).toEqual(string(value));
        }
        // Of a type nobody knows, but it was a string.
        expect(editFor(path, null, { string: 'a' }, '5')).toEqual(string('5'));
        // A string where a number belongs is corrected by typing one.
        expect(editFor(path, 'integer', { string: 'a' }, '5')).toEqual(text('5'));
    });

    test('an open bracket is YAML to finish, unless the field may hold a text', () => {
        expect(editFor(path, 'yaml', undefined, '[1, 2')).toEqual(text('[1, 2'));
        expect(editFor(path, 'yaml', undefined, ' {a: 1')).toEqual(text(' {a: 1'));
        expect(editFor(path, null, undefined, '[1, 2')).toEqual(string('[1, 2'));
        expect(editFor(path, 'string', undefined, '[1, 2')).toEqual(string('[1, 2'));
    });
});

describe('the edits of a field', () => {
    test('an emptied field of an agent goes back to the default of the class', () => {
        expect(valueEdits(path, 'float', { text: '1.0' }, '')).toEqual([{ op: 'remove', path }]);
        expect(valueEdits(path, 'string', { string: 'a' }, '')).toEqual([{ op: 'remove', path }]);
    });

    test('an emptied value of a ConfigMap is an empty text', () => {
        expect(valueEdits(path, null, { string: 'a' }, '')).toEqual([string('')]);
    });

    test('a new value is read as the person chose', () => {
        expect(newValue(path, '5', 'data')).toEqual(text('5'));
        expect(newValue(path, '5', 'text')).toEqual(string('5'));
    });

    test('a reference is replaced by the value it had, as it was', () => {
        expect(replaceReference('collector', 'limit', { text: '10.0' })).toEqual([
            { op: 'remove', path: ['deployments', 'collector', 'configRefs', 'limit'] },
            { op: 'set', path: ['deployments', 'collector', 'config', 'limit'], text: '10.0' },
        ]);
    });

    test('a value gives way to a ConfigMap, under its own name or another', () => {
        const ref = ['deployments', 'collector', 'configRefs', 'interval'];
        expect(takeFrom('collector', 'interval', 'site', 'interval')(VIEW)).toEqual([
            { op: 'remove', path: ['deployments', 'collector', 'config', 'interval'] },
            { op: 'set', path: [...ref, 'configMap'], string: 'site' },
        ]);
        expect(takeFrom('publisher', 'topic', 'site', 'source')(VIEW)).toEqual([
            { op: 'set', path: ['deployments', 'publisher', 'configRefs', 'topic', 'configMap'],
                string: 'site' },
            { op: 'set', path: ['deployments', 'publisher', 'configRefs', 'topic', 'key'],
                string: 'source' },
        ]);
        expect(() => takeFrom('gone', 'topic', 'site', 'source')(VIEW)).toThrow('gone');
    });

    test('another agent drops the settings it does not have', () => {
        const { agents } = manifest();
        expect(changeAgent('collector', 'Publisher', agents)(VIEW)).toEqual([
            { op: 'set', path: ['deployments', 'collector', 'agent'], string: 'Publisher' },
            { op: 'remove', path: ['deployments', 'collector', 'config', 'interval'] },
            { op: 'remove', path: ['deployments', 'collector', 'configRefs', 'source'] },
        ]);
        // Not a class of that name, whatever JavaScript has under it.
        expect(changeAgent('publisher', 'constructor', agents)(VIEW)).toEqual([
            { op: 'set', path: ['deployments', 'publisher', 'agent'], string: 'constructor' },
        ]);
    });
});

describe('a Route is found by its address', () => {
    const inCode: CodeOnly[] = [{ path: ['gateway', 'routes', 'app.localhost'], text: 'app' }];
    const at = (index: number) => ({ op: 'remove', path: ['gateway', 'routes', index] });

    test('also when an earlier edit has moved it', () => {
        const rename = routeEdit('/news', place => [
            { op: 'set', path: [...place, 'path'], string: '/latest' },
        ]);
        const edit = (index: number) => [
            { op: 'set', path: ['gateway', 'routes', index, 'path'], string: '/latest' }];
        expect(rename(VIEW)).toEqual(edit(1));
        expect(rename(viewWith(view => { view.gateway.routes!.shift(); }))).toEqual(edit(0));
        expect(() => rename(viewWith(view => { view.gateway.routes!.pop(); })))
            .toThrow('the Route /news is no longer there');
    });

    test('the last ones are removed first, so that no position moves', () => {
        expect(removeRoutes(VIEW, [], () => true)).toEqual([at(1), at(0)]);
        expect(removeRoutes(VIEW, inCode, route => route.path === '/news')).toEqual([at(1)]);
    });

    test('when all go and some are in the code, their section goes', () => {
        expect(removeRoutes(VIEW, inCode, () => true)).toEqual([{ op: 'remove', path: ['gateway'] }]);
        expect(removeRoutes({}, inCode, () => true)).toEqual([]);
    });

    test('what needs a Service goes before it, and before its Deployment', () => {
        expect(removeServices(VIEW, [], ['news'])).toEqual([
            at(1), { op: 'remove', path: ['services', 'news'] }]);
        expect(removeDeployment('collector', [])(VIEW)).toEqual([
            at(0), { op: 'remove', path: ['services', 'app'] },
            { op: 'remove', path: ['deployments', 'collector'] },
        ]);
    });

    test('a new one goes after the others there are at that moment', () => {
        const add = addRoute('/more', 'app');
        const place = (view: typeof VIEW) => add(view)[0]!.path;
        expect(place(VIEW)).toEqual(['gateway', 'routes', 2, 'path']);
        expect(place({})).toEqual(['gateway', 'routes', 0, 'path']);
    });
});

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

    test('a text that would pass for a value is quoted, so that they differ', () => {
        const as = (setting: { text: string } | { string: string }) =>
            viewWith(view => { view.configMaps.site!.limit = setting; });
        expect(compare(as({ text: '10' }), as({ string: '10' })))
            .toEqual(['configMaps.site.limit, from 10 to "10"']);
        expect(compare(as({ text: '10.0' }), as({ text: '10' })))
            .toEqual(['configMaps.site.limit, from 10.0 to 10']);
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
