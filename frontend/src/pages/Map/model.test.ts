import { describe, expect, test } from 'vitest';
import type { Connections, MadeCalls } from '../../api/types';
import { job, T, workload } from '../../timeline/fake';
import {
    aJob, called, deployment, expected, failed, from, given, listed, mockup, modelOf, NOW, refused, written,
} from './fake';
import { isQuiet, lookOf, mapModel } from './model';

/** One agent that has `store.save` in its code, and whatever happened of it. */
const pair = (changes: Partial<Connections> = {}) => given({
    services: [{ name: 'store', workload: 'publisher' }],
    workloads: [
        deployment('collector', { written_calls: [written('store', 'save')] }),
        deployment('publisher', { capabilities: ['save'] }),
    ],
    ...changes,
});
const line = (connections: Connections, start: string, end: string) =>
    modelOf(connections).lines.find(item => item.from === start && item.to === end);
const drawn = (changes: Partial<Connections>) =>
    line(pair(changes), 'workload:collector', 'service:store');
const collector = from('collector');

describe('the state of a line', () => {
    test('written in the code and never called', () => {
        expect(drawn({})).toEqual({
            id: 'workload:collector>service:store', from: 'workload:collector',
            to: 'service:store', kind: 'call', state: 'possible', capabilities: ['save'],
            untried: [], code: null, trouble: null, expected: null, failed: null,
        });
    });

    test.each([
        [{ last: NOW - 9.9 }, 'live'], [{ last: NOW - 10 }, 'called'],
        [{ last: NOW - 500, running: 1 }, 'live'],
    ])('called, with %o', (changes, state) => {
        expect(drawn({ calls: [called(collector, 'store', 'publisher', changes)] }))
            .toMatchObject({ state, code: null });
    });

    test.each([400, 403, 404, 409, 429, 504])('refused with %i', code => {
        expect(drawn({ refused: [refused(collector, 'store', code)] }))
            .toMatchObject({ state: 'refused', code });
    });

    test('stopped while it waited is no refusal to look at', () => {
        expect(drawn({ refused: [refused(collector, 'store', 503)] }))
            .toMatchObject({ state: 'called', code: null });
    });

    test.each([[NOW - 50, 'called'], [NOW - 70, 'refused']])(
        'the last attempt counts: served at %i', (last, state) => {
            expect(drawn({
                calls: [called(collector, 'store', 'publisher', { last })],
                refused: [refused(collector, 'store', 429)],
            })).toMatchObject({ state });
        });

    test('what is going on wins over a refusal', () => {
        expect(drawn({
            calls: [
                called(collector, 'store', 'publisher', { last: NOW - 70 }),
                called(collector, 'store', 'publisher', { capability: 'load', running: 1 }),
            ],
            refused: [refused(collector, 'store', 429, NOW - 1)],
        })).toMatchObject({ state: 'live', capabilities: ['load', 'save'] });
    });

    test('a line that is green still tells of a refusal of now', () => {
        const with403 = (last: number, served: number, ...more: string[]) => drawn({
            workloads: [
                deployment('collector', {
                    written_calls: ['save', ...more].map(name => written('store', name)),
                }),
                deployment('publisher'),
            ],
            calls: [called(collector, 'store', 'publisher', { last: served })],
            refused: [refused(collector, 'store', 403, last)],
        });
        expect(with403(NOW - 1, NOW - 3)).toMatchObject({ state: 'live', code: 403 });
        // Served since: with others in the code, it may still be refused for one of those.
        expect(with403(NOW - 3, NOW - 1)).toMatchObject({ state: 'live', code: null });
        expect(with403(NOW - 3, NOW - 1, 'delete')).toMatchObject({ state: 'live', code: 403 });
        expect(with403(NOW - 12, NOW - 1, 'delete')).toMatchObject({ code: null });
    });

    test('knows what is only in the code from what was called', () => {
        const map = given({
            services: [{ name: 'store', workload: 'publisher' }],
            workloads: [
                deployment('collector', {
                    written_calls: [written('store', 'save'), written('store', 'delete')],
                }),
                deployment('publisher'),
            ],
            calls: [called(collector, 'store', 'publisher')],
        });
        expect(line(map, 'workload:collector', 'service:store')).toMatchObject({
            state: 'called', capabilities: ['delete', 'save'], untried: ['delete'],
        });
    });

    test('two lines never have the same id', () => {
        const model = modelOf(given({
            workloads: [
                deployment('a', { written_calls: [written('b>service:c')] }),
                deployment('a>service:b', { written_calls: [written('c')] }),
            ],
        }));
        const ids = model.lines.filter(item => item.kind === 'call').map(item => item.id);
        expect(new Set(ids).size).toBe(2);
    });

    test('a call that is not in the code, and one whose Service is not known', () => {
        const map = given({
            services: [{ name: 'store', workload: 'publisher' }],
            workloads: [
                deployment('collector', { written_calls: [written(null)] }),
                deployment('publisher', { written_calls: [written(null, 'save')] }),
            ],
            calls: [called(collector, 'store', 'publisher')],
        });
        expect(modelOf(map).lines.filter(item => item.kind === 'call')).toEqual([
            expect.objectContaining({ from: 'workload:collector', state: 'called' }),
        ]);
    });

    test('a workload may call its own Service', () => {
        const map = pair({ calls: [called(from('publisher'), 'store', 'publisher')] });
        expect(line(map, 'workload:publisher', 'service:store')?.state).toBe('called');
    });
});

describe('the calls that ended with an error', () => {
    const save = (changes: Partial<MadeCalls>) => called(collector, 'store', 'publisher', changes);

    test.each([
        ['failed', failed(3), { kind: 'failed', count: 3 }],
        ['expected', expected(2), { kind: 'expected', count: 2 }],
        ['both: the failures win', { ...failed(1), ...expected(9) }, { kind: 'failed', count: 1 }],
        ['almost five seconds ago', failed(3, 'no', NOW - 4.9), { kind: 'failed', count: 3 }],
        ['five seconds ago', failed(3, 'no', NOW - 5), null],
        ['a failure of long ago and an expected error of now',
            { ...failed(1, 'no', NOW - 400), ...expected(9) }, { kind: 'expected', count: 9 }],
        ['never', {}, null],
    ])('%s', (_, changes, trouble) => {
        expect(drawn({ calls: [save(changes)] })).toMatchObject({ state: 'called', trouble });
    });

    test('are still there when others go well', () => {
        expect(drawn({ calls: [save({ ...failed(1), last: NOW, running: 1, count: 1000 })] }))
            .toMatchObject({ state: 'live', trouble: { kind: 'failed', count: 1 } });
    });

    test('of several capabilities are added up, and the last is told', () => {
        expect(drawn({
            calls: [
                save({ capability: 'delete', ...failed(2, 'late', NOW - 4) }),
                save({ ...failed(1, 'early', NOW - 50) }), save({ capability: 'read' }),
            ],
        })).toMatchObject({
            failed: { count: 3, last: NOW - 4, message: 'late' }, expected: null,
            trouble: { kind: 'failed', count: 3 },
        });
    });

    test('do not hide a refusal', () => {
        const refusal = drawn({
            calls: [save({ ...failed(1), last: NOW - 70 })],
            refused: [refused(collector, 'store', 429)],
        })!;
        expect(refusal).toMatchObject({ state: 'refused', trouble: { kind: 'failed', count: 1 } });
        expect(lookOf(refusal)).toBe('refused');
    });

    test('give their colour to the line, also while it is live', () => {
        const look = (changes: Partial<MadeCalls>) => lookOf(drawn({ calls: [save(changes)] })!);
        expect(look({ ...failed(1), running: 1 })).toBe('failed');
        expect(look(expected(1))).toBe('expected');
        expect(look({ running: 1 })).toBe('live');
    });

    test('bring out the line of a client, which is not drawn otherwise', () => {
        const cli = from('cli', 'client');
        const quiet = (changes: Partial<MadeCalls>) => isQuiet(line(
            pair({ calls: [called(cli, 'store', 'publisher', changes)] }),
            'client:cli', 'service:store')!);
        expect(quiet({})).toBe(true);
        expect(quiet({ running: 1 })).toBe(false);
        expect(quiet(expected(1))).toBe(false);
        expect(quiet(failed(1, 'no', NOW - 900))).toBe(true);
    });
});

describe('Services', () => {
    test.each([
        ['in the code', { written_calls: [written('archive')] }, [], 'rows'],
        ['refused', {}, [refused(collector, 'archive', 404)], 'asked'],
    ])('one that is not registered, %s', (_, code, refusals, where) => {
        const model = modelOf(given({
            services: [{ name: 'store', workload: 'publisher' }],
            workloads: [deployment('collector', code), deployment('publisher'), aJob('last')],
            refused: refusals,
        }));
        const row = { workload: null, services: [{ name: 'archive', registered: false }] };
        expect(model.rows.filter(({ workload: name }) => name === null))
            .toEqual(where === 'rows' ? [row] : []);
        expect(model.asked).toEqual(where === 'asked' ? ['archive'] : []);
        expect(model.lines.map(item => item.to)).toContain('service:archive');
    });

    test('one that leads to a workload that is not there', () => {
        expect(modelOf(given({ services: [{ name: 'store', workload: 'gone' }] })).rows)
            .toEqual([{ workload: null, services: [{ name: 'store', registered: true }] }]);
    });

    test('several of one workload share its row', () => {
        const map = pair({
            services: [
                { name: 'archive', workload: 'publisher' }, { name: 'store', workload: 'publisher' },
            ],
        });
        expect(modelOf(map).rows[0]).toEqual({
            workload: 'publisher',
            services: [
                { name: 'archive', registered: true }, { name: 'store', registered: true },
            ],
        });
    });
});

describe('the ways in', () => {
    const routed = (changes: Partial<Connections> = {}) => pair({
        gateway: { host: '127.0.0.1', port: 8001 },
        routes: [
            { address: '/save', service: 'store', capabilities: ['save'] },
            { address: '/idle', service: 'store', capabilities: ['save'] },
        ],
        ...changes,
    });
    const states = (map: Connections) => Object.fromEntries(modelOf(map).lines
        .filter(item => item.from !== 'workload:collector' && item.kind !== 'open')
        .filter(item => !item.to.startsWith('door:commands'))
        .map(item => [item.id, `${item.kind} ${item.state}`]));

    test('from HTTP to the Service, each part as the calls of the Route', () => {
        expect(states(routed())).toEqual({
            'client:http>door:gateway': 'way possible',
            'door:gateway>route:/save': 'way possible',
            'door:gateway>route:/idle': 'way possible',
            'route:/save>service:store': 'call possible',
            'route:/idle>service:store': 'call possible',
        });
        const calls = [called(from('/save', 'route'), 'store', 'publisher', { running: 1 })];
        expect(states(routed({ calls }))).toEqual({
            'client:http>door:gateway': 'way live',
            'door:gateway>route:/save': 'way live',
            'door:gateway>route:/idle': 'way possible',
            'route:/save>service:store': 'call live',
            'route:/idle>service:store': 'call possible',
        });
    });

    test('the error of a Route is on the whole way', () => {
        const connections = given({
            gateway: { host: '127.0.0.1', port: 8001 },
            routes: [
                { address: '/a', service: 'store', capabilities: ['save'] },
                { address: '/b', service: 'store', capabilities: ['save'] },
            ],
            services: [{ name: 'store', workload: 'publisher' }],
            workloads: [deployment('publisher', { capabilities: ['save'] })],
            calls: [called(from('/a', 'route'), 'store', 'publisher', expected(2))],
        });
        const kinds = modelOf(connections).lines.filter(item => item.kind !== 'open')
            .map(({ from: start, to, trouble }) => [start, to, trouble?.kind]);
        expect(kinds).toEqual(expect.arrayContaining([
            ['client:http', 'door:gateway', 'expected'],
            ['door:gateway', 'route:/a', 'expected'], ['door:gateway', 'route:/b', undefined],
            ['route:/a', 'service:store', 'expected'], ['route:/b', 'service:store', undefined],
        ]));
    });

    test('with the gateway off nothing comes in, and the client is still there', () => {
        const model = modelOf(routed({ gateway: null }));
        expect(model.gateway).toBeNull();
        expect(model.clients[0]).toEqual({ id: 'client:http', seen: null });
        expect(model.lines.filter(item => item.kind === 'way' && item.id.includes('gateway')))
            .toEqual([]);
        expect(model.routes).toEqual(['/save', '/idle']);
    });

    test('says when HTTP was last heard of', () => {
        const calls = [called(from('/save', 'route'), 'store', 'publisher', { last: 940 })];
        expect(modelOf(routed({
            calls, refused: [refused(from('/idle', 'route'), 'store', 429, 950)],
        })).clients[0]).toEqual({ id: 'client:http', seen: 950 });
    });

    test('the clients of the command interface', () => {
        const model = modelOf(pair({
            clients: [{ name: 'cli', last: 991 }, { name: 'mcp_server', last: 990 }],
        }));
        expect(model.clients.map(item => item.id))
            .toEqual(['client:http', 'client:mcp_server', 'client:cli', 'client:web_interface']);
        const way = (name: string) =>
            model.lines.find(item => item.id === `client:${name}>door:commands`);
        expect(['cli', 'mcp_server', 'web_interface'].map(name => way(name)?.state))
            .toEqual(['live', 'called', 'possible']);
        expect(modelOf(pair({ clients: [{ name: 'other', last: 1 }] })).clients.at(-1))
            .toEqual({ id: 'client:other', seen: 1 });
    });

    test('an assistant and the CLI can call every Service that offers something', () => {
        const open = (map: Connections) => modelOf(map).lines
            .filter(item => item.kind === 'open').map(item => `${item.id} ${item.state}`);
        expect(open(pair())).toEqual([
            'client:mcp_server>service:store possible', 'client:cli>service:store possible',
        ]);
        expect(open(pair({
            clients: [{ name: 'other', last: 1 }],
            calls: [
                called(from('mcp_server', 'client'), 'store', 'publisher', { last: NOW - 2 }),
                called(from('other', 'client'), 'store', 'publisher'),
            ],
            refused: [refused(from('cli', 'client'), 'store', 429, NOW - 60)],
        }))).toEqual([
            'client:mcp_server>service:store live', 'client:cli>service:store refused',
            'client:other>service:store called',
        ]);
    });

    test('a client that writes a wrong name adds nothing to the drawing', () => {
        const wrong = modelOf(pair({
            refused: [refused(from('cli', 'client'), 'stroe', 404, NOW)],
        }));
        expect(wrong.rows).toEqual(modelOf(pair()).rows);
        expect(wrong.lines.map(item => item.id)).toEqual(modelOf(pair()).lines.map(item => item.id));
    });
});

test('a ConfigMap is tied to each workload that takes values from it', () => {
    const model = modelOf(mockup());
    expect(model.configMaps).toEqual(['limits', 'site']);
    expect(model.lines.filter(item => item.kind === 'values').map(item => item.id)).toEqual([
        'config:site>workload:collector', 'config:limits>workload:publisher',
        'config:site>workload:sensor',
    ]);
});

describe('the order', () => {
    const many = (changes: Partial<Connections> = {}) => given({
        gateway: { host: '127.0.0.1', port: 8001 },
        routes: [
            { address: '/z', service: 'zeta', capabilities: [] },
            { address: '/b', service: 'beta', capabilities: [] },
        ],
        services: ['alpha', 'beta', 'gamma', 'zeta'].map(name => ({ name, workload: `w-${name}` })),
        workloads: [
            aJob('a-job'), deployment('b-alone'), deployment('a-alone'),
            deployment('w-gamma'), deployment('w-beta'), deployment('w-alpha'),
            deployment('w-zeta', { config_maps: ['m'] }),
        ],
        config_maps: ['m'],
        ...changes,
    });

    test('Routes first, then Services, then the others, then the Jobs', () => {
        const model = modelOf(many());
        expect(model.rows.map(row => row.workload))
            .toEqual(['w-zeta', 'w-beta', 'w-alpha', 'w-gamma']);
        expect(model.alone).toEqual(['workload:a-alone', 'workload:b-alone', 'workload:a-job']);
        const callers = modelOf(many({
            services: [],
            workloads: [
                aJob('a-job', { written_calls: [written('beta')] }),
                deployment('c', { config_maps: ['m'] }),
                deployment('b', { written_calls: [written('beta')] }),
            ],
        }));
        expect(callers.rows.map(row => row.workload)).toEqual(['b', 'c', 'a-job', null, null]);
    });

    test('nothing that happens changes it', () => {
        const places = ({ rows, alone, routes, configMaps }: ReturnType<typeof modelOf>) =>
            ({ rows, alone, routes, configMaps });
        const quiet = places(modelOf(many()));
        const busy = many({
            clients: [{ name: 'other', last: NOW }],
            calls: [
                called(from('b-alone'), 'gamma', 'w-gamma', { running: 1 }),
                called(from('/b', 'route'), 'beta', 'w-beta'),
            ],
            refused: [refused(from('a-alone'), 'zeta', 409)],
        });
        const workloads = listed(busy).map(item => (item.workload_type === 'job' ? item
            : { ...item, desired_replicas: 5, ready: 0, queued: 5 }));
        expect(places(mapModel({
            connections: busy, workloads, runs: [], endedSeen: {}, now: NOW,
        }))).toEqual(quiet);
    });

    test('a name asked for at run time comes after all the rest', () => {
        const before = modelOf(many());
        const after = modelOf(many({ refused: [refused(from('a-alone'), 'archive', 404)] }));
        expect(after).toMatchObject({ rows: before.rows, alone: before.alone, asked: ['archive'] });
    });
});

test('Services that are not registered stay in the order they were first asked for', () => {
    const asking = (...names: string[]) => given({
        workloads: [deployment('a', { written_calls: [written('written')] })],
        refused: names.map(name => refused(from('a'), name, 404)),
    });
    const order = (connections: Connections, asked: string[]) => mapModel({
        connections, workloads: listed(connections), runs: [], endedSeen: {}, now: NOW, asked,
    });
    const inCode = { workload: null, services: [{ name: 'written', registered: false }] };
    expect(order(asking('later'), []).rows.at(-1)).toEqual(inCode);
    expect(order(asking('later'), []).asked).toEqual(['later']);
    expect(order(asking('early', 'later'), ['later']).asked).toEqual(['later', 'early']);
});

describe('what is not connected', () => {
    test('is what has nothing declared: the Deployments, the ConfigMaps, then the Jobs', () => {
        const model = modelOf(pair({
            config_maps: ['unused', 'values'],
            workloads: [
                aJob('nightly'), deployment('z-idle'), deployment('idle'),
                deployment('taker', { config_maps: ['values'] }),
                deployment('at-run-time', { written_calls: [written(null)] }),
                deployment('lost', { written_calls: [written('nowhere')] }),
                deployment('publisher', { capabilities: ['save'] }),
            ],
        }));
        expect(model.rows.map(row => row.workload))
            .toEqual(['publisher', 'at-run-time', 'lost', 'taker', null]);
        expect(model.alone).toEqual(
            ['workload:idle', 'workload:z-idle', 'config:unused', 'workload:nightly']);
        expect(model.configMaps).toEqual(['values']);
    });

    test('a call to a Service chosen at run time has its place before it is made', () => {
        const [quiet, busy] = [[], [called(from('chooser'), 'store', 'publisher')]].map(calls =>
            modelOf(pair({
                workloads: [
                    deployment('chooser', { written_calls: [written(null)] }), deployment('publisher'),
                ],
                calls,
            })));
        const linesOf = (model: typeof quiet) =>
            model!.lines.filter(item => item.from === 'workload:chooser').map(item => item.to);
        expect(quiet!.rows.map(row => row.workload)).toEqual(['publisher', 'chooser']);
        expect(busy).toMatchObject({ rows: quiet!.rows, alone: quiet!.alone });
        expect([linesOf(quiet), linesOf(busy)]).toEqual([[], ['service:store']]);
    });

    test('a call that is in no code draws a line and connects nothing', () => {
        const idle = [deployment('idle'), deployment('publisher')];
        const model = modelOf(pair({
            workloads: idle, calls: [called(from('idle'), 'store', 'publisher', { running: 1 })],
        }));
        expect(model.alone).toEqual(['workload:idle']);
        expect(model.lines.find(item => item.from === 'workload:idle')).toMatchObject(
            { to: 'service:store', state: 'live' });
    });

    test('a Service that only a Route has is declared', () => {
        const model = modelOf(pair({
            routes: [{ address: '/a', service: 'archive', capabilities: [] }],
        }));
        expect(model.rows.at(-1)!.services).toEqual([{ name: 'archive', registered: false }]);
        expect(model.asked).toEqual([]);
    });
});

test('the Jobs are those of the Overview, and those behind a Service', () => {
    const names = ['one', 'two', 'three', 'four', 'five', 'six', 'served'];
    const connections = given({
        services: [{ name: 'store', workload: 'served' }],
        config_maps: ['m'],
        workloads: names.map(name => aJob(name, {
            config_maps: ['m'], written_calls: [written('nowhere')],
        })),
    });
    const workloads = names.map(name => job(name, { workload_id: name, result: 'succeeded' }));
    const endedSeen = Object.fromEntries(
        workloads.map((item, i) => [item.workload_id, T + 100 - i]));
    const model = mapModel({ connections, workloads, runs: [], endedSeen, now: T + 200 });
    expect(model.rows.map(row => row.workload))
        .toEqual(['served', 'one', 'two', 'three', 'four', 'five', null]);
    expect(model.olderJobs).toBe(1);
    expect(model.lines.some(item => item.id.includes('workload:six'))).toBe(false);
});

test('a workload that only one of the two answers knows', () => {
    const model = mapModel({
        connections: given({ workloads: [deployment('gone', { config_maps: ['m'] })] }),
        workloads: [workload('new')], runs: [], endedSeen: {}, now: NOW,
    });
    expect(model.rows).toEqual([]);
    expect(model.alone).toEqual(['workload:new', 'config:m']);
    expect(model.lines.filter(item => item.kind !== 'way')).toEqual([]);
});
