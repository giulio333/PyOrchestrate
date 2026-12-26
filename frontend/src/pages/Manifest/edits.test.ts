import { describe, expect, test } from 'vitest';
import type { CodeOnly } from '../../api/types';
import {
    addRoute, addValue, changeAgent, editFor, isData, jobAttempts, newValue, Refused, removeDeployment,
    removeRoute, removeServices, renameRoute, replaceReference, routeEdit, takeFrom, valueEdits,
} from './edits';
import { manifest, VIEW, viewWith } from './fake';
import { matched, NO_ROUTES } from './routeIds';

const { known } = matched(NO_ROUTES, VIEW);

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
    const LIMIT = ['deployments', 'collector', 'config', 'interval'];
    const SOURCE = ['configMaps', 'site', 'source'];

    test('an emptied field of an agent goes back to the default of the class', () => {
        expect(valueEdits(LIMIT, 'float', '')(VIEW, known)).toEqual([{ op: 'remove', path: LIMIT }]);
        // It was never there, for instance because an earlier edit was refused.
        const topic = ['deployments', 'publisher', 'config', 'topic'];
        expect(valueEdits(topic, 'string', '')(VIEW, known)).toEqual([]);
    });

    test('an emptied value of a ConfigMap is an empty text', () => {
        expect(valueEdits(SOURCE, null, '')(VIEW, known))
            .toEqual([{ op: 'set', path: SOURCE, string: '' }]);
    });

    test('a value is read as the one there is by then', () => {
        expect(valueEdits(LIMIT, null, '5')(VIEW, known))
            .toEqual([{ op: 'set', path: LIMIT, text: '5.0' }]);
        const now = viewWith(view => {
            view.deployments.collector!.config!.interval = { string: 'often' };
        });
        expect(valueEdits(LIMIT, null, '5')(now, known))
            .toEqual([{ op: 'set', path: LIMIT, string: '5' }]);
    });

    test('a new value is read as the person chose', () => {
        expect(newValue(path, '5', 'data')).toEqual(text('5'));
        expect(newValue(path, '5', 'text')).toEqual(string('5'));
    });

    test('is not added to a ConfigMap that is gone', () => {
        expect(addValue('site', 'key', '5', 'data')(VIEW, known)).toEqual([text('5')]);
        expect(() => addValue('gone', 'key', '5', 'data')(VIEW, known)).toThrow('gone');
    });

    test('a reference is replaced by the value it has by then, as it is', () => {
        const replace = replaceReference('deployments', 'collector', 'source');
        const [ref, config] = ['configRefs', 'config'].map(part =>
            ['deployments', 'collector', part, 'source']);
        expect(replace(VIEW, known)).toEqual([
            { op: 'remove', path: ref }, { op: 'set', path: config, string: 'floor-2' }]);
        const later = viewWith(view => { view.configMaps.site!.source = { text: '10.0' }; });
        expect(replace(later, known)[1]).toEqual({ op: 'set', path: config, text: '10.0' });
        const gone = viewWith(view => { delete view.deployments.collector!.configRefs; });
        expect(() => replace(gone, known)).toThrow('no longer takes source');
    });

    test('a value gives way to a ConfigMap, under its own name or another', () => {
        const ref = ['deployments', 'collector', 'configRefs', 'interval'];
        expect(takeFrom('deployments', 'collector', 'interval', 'site', 'interval')(VIEW, known)).toEqual([
            { op: 'remove', path: ['deployments', 'collector', 'config', 'interval'] },
            { op: 'set', path: [...ref, 'configMap'], string: 'site' },
        ]);
        expect(takeFrom('deployments', 'publisher', 'topic', 'site', 'source')(VIEW, known)).toEqual([
            { op: 'set', path: ['deployments', 'publisher', 'configRefs', 'topic', 'configMap'],
                string: 'site' },
            { op: 'set', path: ['deployments', 'publisher', 'configRefs', 'topic', 'key'],
                string: 'source' },
        ]);
        expect(() => takeFrom('deployments', 'gone', 'topic', 'site', 'source')(VIEW, known)).toThrow('gone');
    });

    test('another agent drops the settings it does not have', () => {
        const { agents } = manifest();
        expect(changeAgent('deployments', 'collector', 'Publisher', agents)(VIEW, known)).toEqual([
            { op: 'set', path: ['deployments', 'collector', 'agent'], string: 'Publisher' },
            { op: 'remove', path: ['deployments', 'collector', 'config', 'interval'] },
            { op: 'remove', path: ['deployments', 'collector', 'configRefs', 'source'] },
        ]);
        // Not a class of that name, whatever JavaScript has under it.
        expect(changeAgent('deployments', 'publisher', 'constructor', agents)(VIEW, known)).toEqual([
            { op: 'set', path: ['deployments', 'publisher', 'agent'], string: 'constructor' },
        ]);
    });
});

describe('the settings of a Job', () => {
    const view = viewWith(each => {
        each.jobs = { nightly: {
            agent: 'Collector', config: { interval: { text: '1.0' } },
            configRefs: { source: { configMap: 'site' }, limit: { configMap: 'gone' } },
        } };
    });
    const at = (...path: string[]) => ['jobs', 'nightly', ...path];

    test('are edited as those of a Deployment', () => {
        expect(takeFrom('jobs', 'nightly', 'interval', 'site', 'limit')(view, known)).toEqual([
            { op: 'remove', path: at('config', 'interval') },
            { op: 'set', path: at('configRefs', 'interval', 'configMap'), string: 'site' },
            { op: 'set', path: at('configRefs', 'interval', 'key'), string: 'limit' },
        ]);
        expect(replaceReference('jobs', 'nightly', 'source')(view, known)).toEqual([
            { op: 'remove', path: at('configRefs', 'source') },
            { op: 'set', path: at('config', 'source'), string: 'floor-2' },
        ]);
        expect(changeAgent('jobs', 'nightly', 'Publisher', manifest().agents)(view, known)).toEqual([
            { op: 'set', path: at('agent'), string: 'Publisher' },
            { op: 'remove', path: at('config', 'interval') },
            { op: 'remove', path: at('configRefs', 'source') },
            { op: 'remove', path: at('configRefs', 'limit') },
        ]);
        expect(() => takeFrom('jobs', 'collector', 'interval', 'site', 'limit')(view, known))
            .toThrow('the Job collector is no longer there');
    });

    test('emptied, the attempts go back to the one there is without them', () => {
        expect(jobAttempts('nightly', '')(view, known))
            .toEqual([{ op: 'set', path: at('maxAttempts'), text: '1' }]);
        expect(jobAttempts('nightly', '4')(view, known))
            .toEqual([{ op: 'set', path: at('maxAttempts'), text: '4' }]);
        // For the server to say what is wrong.
        expect(jobAttempts('nightly', 'many')(view, known))
            .toEqual([{ op: 'set', path: at('maxAttempts'), string: 'many' }]);
    });

    test('a reference that lost its ConfigMap gives way to a value to write', () => {
        const replace = replaceReference('jobs', 'nightly', 'limit');
        expect(replace(view, known)).toEqual([{ op: 'remove', path: at('configRefs', 'limit') }]);
        expect(() => replaceReference('jobs', 'nightly', 'interval')(view, known))
            .toThrow('nightly no longer takes interval from a ConfigMap');
        // The replicas of a Deployment go on with the value they have: it is not dropped.
        const lost = viewWith(each => { delete each.configMaps.site; });
        expect(() => replaceReference('deployments', 'collector', 'source')(lost, known))
            .toThrow('no longer takes source');
    });
});

describe('a Route is found by its number', () => {
    const code_only: CodeOnly[] = [{ path: ['gateway', 'routes', 'app.localhost'], text: 'app' }];
    const inCode = manifest({ code_only });
    const plain = manifest();
    const at = (index: number) => ({ op: 'remove', path: ['gateway', 'routes', index] });
    const [capacity, news] = known as [typeof known[0], typeof known[0]];

    test('also when an earlier edit has moved it, or given it another path', () => {
        const rename = renameRoute(news!, '/latest');
        const edit = (index: number) => [
            { op: 'set', path: ['gateway', 'routes', index, 'path'], string: '/latest' }];
        expect(rename(VIEW, known)).toEqual(edit(1));
        const first = viewWith(view => { view.gateway.routes!.shift(); });
        expect(rename(first, [news!])).toEqual(edit(0));
        expect(rename(VIEW, [capacity!, { ...news!, path: '/else' }])).toEqual(edit(1));
        const last = viewWith(view => { view.gateway.routes!.pop(); });
        expect(() => rename(last, [capacity!])).toThrow('the Route /news is no longer there');
    });

    test('a path in use is refused, unless it is its own', () => {
        expect(() => renameRoute(news!, '/capacity')(VIEW, known))
            .toThrow(new Refused('/capacity already exists'));
        expect(renameRoute(news!, '/news')(VIEW, known)).toHaveLength(1);
    });

    test('two of one path are two', () => {
        const twins = viewWith(view => { view.gateway.routes![1]!.path = '/capacity'; });
        const both = [capacity!, { ...news!, path: '/capacity' }];
        const edit = routeEdit(both[1]!, place => [{ op: 'remove', path: place }]);
        expect(edit(twins, both)).toEqual([at(1)]);
        expect(removeRoute(both[0]!, plain)(twins, both)).toEqual([at(0)]);
    });

    test('one that is gone is not removed again', () => {
        expect(removeRoute(news!, inCode)(VIEW, known)).toEqual([at(1)]);
        expect(removeRoute(news!, inCode)(VIEW, [capacity!])).toEqual([]);
    });

    test('the last ones are removed first, so that no position moves', () => {
        expect(removeServices(VIEW, plain, ['app', 'news']).slice(0, 2)).toEqual([at(1), at(0)]);
    });

    test('when all go and some are in the code, their section goes', () => {
        expect(removeServices(VIEW, inCode, ['app', 'news'])[0])
            .toEqual({ op: 'remove', path: ['gateway'] });
        expect(removeServices({}, inCode, [])).toEqual([]);
    });

    test('when the only ones are of the draft, their section goes as it came', () => {
        const { gateway: _, ...view } = VIEW;
        const bare = manifest({ view });
        const section = { op: 'remove', path: ['gateway'] };
        expect(removeServices(VIEW, bare, ['app', 'news'])[0]).toEqual(section);
        expect(removeRoute(capacity!, bare)(VIEW, known)).toEqual([at(0)]);
        // Those that run cannot all go without a restart: the server says so.
        expect(removeServices(VIEW, plain, ['app', 'news'])).not.toContainEqual(section);
    });

    test('what needs a Service goes before it, and before its Deployment', () => {
        expect(removeServices(VIEW, plain, ['news'])).toEqual([
            at(1), { op: 'remove', path: ['services', 'news'] }]);
        expect(removeDeployment('collector', plain)(VIEW, known)).toEqual([
            at(0), { op: 'remove', path: ['services', 'app'] },
            { op: 'remove', path: ['deployments', 'collector'] },
        ]);
    });

    test('a new one goes after the others there are at that moment', () => {
        const add = addRoute('/more', 'app', 8001);
        const place = (view: typeof VIEW) => add(view, known)[0]!.path;
        expect(place(VIEW)).toEqual(['gateway', 'routes', 2, 'path']);
        expect(place({ gateway: {} })).toEqual(['gateway', 'routes', 0, 'path']);
    });

    test('the first one brings the port of the gateway, which cannot change', () => {
        const ports = (view: typeof VIEW, port: number) => addRoute('/more', 'app', port)(view, [])
            .filter(edit => edit.path[1] === 'port');
        expect(ports({}, 0)).toEqual([{ op: 'set', path: ['gateway', 'port'], text: '0' }]);
        expect(ports(VIEW, 8123)).toEqual([]);
    });
});
