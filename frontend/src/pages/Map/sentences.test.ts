import { describe, expect, test } from 'vitest';
import type { Connections } from '../../api/types';
import { job, workload } from '../../timeline/fake';
import {
    aJob, called, deployment, expected, failed, from, given, mockup, modelOf, NOW, refused, written,
} from './fake';
import { mapModel } from './model';
import { ago, counted, mapNote, sentence } from './sentences';

const said = (connections: Connections, node: string | null) =>
    sentence(node, modelOf(connections), connections, NOW);
const report = (changes: Partial<Connections> = {}, calls = [written('archive')]) => given({
    services: [
        { name: 'reports', workload: 'report-workers' }, { name: 'store', workload: 'publisher' },
    ],
    workloads: [
        aJob('nightly-report', { written_calls: calls }),
        deployment('publisher'), deployment('report-workers', { capabilities: ['summarize'] }),
    ],
    ...changes,
});
const nightly = from('nightly-report');

test('with nothing pointed at', () => {
    expect(said(mockup(), null)).toEqual({
        title: 'Everything the orchestrator runs, and how it is connected.',
        more: 'Point at anything to follow its connections.',
    });
});

describe('a workload', () => {
    test('that calls', () => {
        expect(said(mockup(), 'workload:collector')).toEqual({
            title: 'collector calls latest of sensors and save of store.',
            more: 'Written in collector.py, lines 42 and 48. Takes values from site.',
        });
        expect(said(mockup(), 'workload:publisher')).toEqual({
            title: 'publisher calls summarize of reports.',
            more: 'Written in publisher.py, line 30. Reached as store. Takes values from limits.',
        });
    });

    test('that never tried', () => {
        const connections = given({
            services: [{ name: 'reports', workload: 'gone' }],
            workloads: [aJob('nightly-report', { written_calls: [written('reports', 'summarize')] })],
        });
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report can call summarize of reports, and has not tried yet.',
            more: 'Written in jobs.py, line 12.',
        });
    });

    test('that calls one Service and could call another', () => {
        const connections = report(
            { calls: [called(nightly, 'store', 'publisher')] },
            [written('store', 'save'), written('reports', null, null, 'other.py')]);
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls save of store.',
            more: 'It can also call reports. Written in jobs.py, line 12, and other.py.',
        });
    });

    test.each([
        [400, 'archive', 'The arguments do not fit.'],
        [403, 'archive', 'It has side effects, and the caller did not allow them.'],
        [404, 'archive', 'There is no Service with this name.'],
        [404, 'reports', 'It had no such capability, or was not registered yet.'],
        [409, 'reports', 'No replica is ready.'],
        [429, 'reports', 'Too many calls of this agent were waiting already.'],
        [504, 'reports', 'No replica was free in time.'],
    ])('refused with %i by %s', (code, service, reason) => {
        const connections = report(
            { refused: [refused(nightly, service, code)] }, [written(service)]);
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: `nightly-report could not reach ${service}.`,
            more: `${reason} Written in jobs.py, line 12.`,
        });
    });

    test('refused by one Service and served by another', () => {
        const connections = report({
            refused: [refused(nightly, 'archive', 404)],
            calls: [called(nightly, 'store', 'publisher')],
        });
        expect(said(connections, 'workload:nightly-report').more).toBe(
            'There is no Service with this name. It calls save of store. Written in jobs.py, line 12.');
    });

    test('refused now and then, while other calls go on', () => {
        const connections = report({
            calls: [called(nightly, 'store', 'publisher', { last: NOW - 3 })],
            refused: [refused(nightly, 'store', 403, NOW - 1)],
        }, [written('store', 'save')]);
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls save of store.',
            more: 'A call to store was refused. It has side effects, and the caller did not allow '
                + 'them. Written in jobs.py, line 12.',
        });
        expect(said(connections, 'service:store').more).toBe('Called by nightly-report. A call '
            + 'of nightly-report was refused. It has side effects, and the caller did not allow them.');
        expect(mapNote(modelOf(connections)))
            .toEqual({ note: 'A call of nightly-report to store was refused', tone: 'bad' });
    });

    test('that has not tried all it can call', () => {
        const connections = report(
            { calls: [called(nightly, 'store', 'publisher')] },
            [written('store', 'save'), written('store', 'delete'), written('reports', 'summarize')]);
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls save of store.',
            more: 'It can also call delete of store and summarize of reports. '
                + 'Written in jobs.py, line 12.',
        });
    });

    test('that is too new for its connections to be known', () => {
        const connections = given();
        const model = mapModel({
            connections, workloads: [workload('fresh')], runs: [], endedSeen: {}, now: NOW,
        });
        expect(sentence('workload:fresh', model, connections, NOW))
            .toEqual({ title: 'fresh has just been added.', more: '' });
    });

    test('that chooses at run time the Service it is seen to call', () => {
        const connections = report(
            { calls: [called(nightly, 'store', 'publisher')] }, [written(null, null, 20)]);
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls save of store.',
            more: 'It calls a Service chosen at run time, in jobs.py, line 20.',
        });
    });

    test('that chooses a Service at run time', () => {
        const connections = report({}, [written('reports', 'summarize'), written(null, null, 20)]);
        expect(said(connections, 'workload:nightly-report').more).toBe('Written in jobs.py, line 12. '
            + 'It also calls a Service chosen at run time, in jobs.py, line 20.');
        expect(said(report({}, [written(null, null, 20)]), 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls a Service chosen at run time.',
            more: 'Written in jobs.py, line 20.',
        });
    });

    test('that only answers, only takes values, or does nothing of this', () => {
        expect(said(mockup(), 'workload:report-workers'))
            .toEqual({ title: 'report-workers is reached as reports.', more: '' });
        const alone = given({
            workloads: [
                deployment('sampler', { capabilities: ['reading'] }),
                deployment('reader', { config_maps: ['site', 'limits'] }), aJob('cleanup'),
            ],
        });
        expect(said(alone, 'workload:sampler')).toEqual({
            title: 'sampler has no Service.',
            more: 'Nobody can call its capabilities.',
        });
        expect(said(alone, 'workload:reader'))
            .toEqual({ title: 'reader takes values from limits and site.', more: '' });
        expect(said(alone, 'workload:cleanup'))
            .toEqual({ title: 'cleanup is connected to nothing.', more: '' });
    });

    test('with more to say than anyone would read', () => {
        const names = ['a', 'b', 'c', 'd', 'e'];
        const connections = report({}, names.map((name, i) => written(name, null, i + 1)));
        expect(said(connections, 'workload:nightly-report')).toEqual({
            title: 'nightly-report can call a, b and 3 more, and has not tried yet.',
            more: 'Written in jobs.py, lines 1, 2 and 3 more.',
        });
    });
});

describe('a Service', () => {
    test('and who calls it', () => {
        expect(said(mockup(), 'service:reports')).toEqual({
            title: 'reports is the way into report-workers.',
            more: 'Called by publisher and /reports. nightly-report can call it.',
        });
        expect(said(report(), 'service:store').more).toBe('Nothing calls it.');
        expect(said(report({ refused: [refused(nightly, 'store', 409)] }), 'service:store').more)
            .toBe('nightly-report could not reach it. No replica is ready.');
    });

    test('called by a Job that is not drawn', () => {
        const connections = given({
            services: [{ name: 'store', workload: 'publisher' }],
            workloads: [
                deployment('publisher'),
                ...['one', 'two', 'three', 'four', 'five', 'six'].map(name => aJob(name)),
                aJob('old', { written_calls: [written('store', 'save')] }),
            ],
        });
        const workloads = connections.workloads.map(({ name, type }) => (type === 'job'
            ? job(name, { workload_id: name, result: 'succeeded' }) : workload(name)));
        const model = mapModel({
            connections, workloads, runs: [], endedSeen: { old: 1 }, now: NOW,
        });
        // The five that are drawn are the first of those without a time.
        const drawn = model.rows.map(row => row.workload);
        const shown = { ...model, rows: model.rows.filter(row => row.workload !== 'old'),
            lines: model.lines.filter(line => line.from !== 'workload:old') };
        expect(drawn).toContain('publisher');
        expect(sentence('service:store', shown, connections, NOW).more)
            .toBe('old, not drawn here, can call it.');
    });

    test('that is not registered', () => {
        expect(said(report(), 'service:archive')).toEqual(
            { title: 'archive is not registered.', more: 'nightly-report calls it.' });
        const both = given({
            workloads: ['a', 'b'].map(name =>
                deployment(name, { written_calls: [written('archive')] })),
        });
        expect(said(both, 'service:archive').more).toBe('a and b call it.');
    });

    test('that leads nowhere', () => {
        const connections = given({ services: [{ name: 'reports', workload: 'report-workers' }] });
        expect(said(connections, 'service:reports')).toEqual(
            { title: 'reports leads to report-workers, which is not there.', more: '' });
    });
});

test('a Route', () => {
    expect(said(mockup(), 'route:/reports')).toEqual(
        { title: '/reports reaches the Service reports.', more: 'It opens summarize.' });
    const busy = { ...mockup(), calls: [], refused: [refused(from('/reports', 'route'), 'reports', 429)] };
    expect(said(busy, 'route:/reports').more)
        .toBe('It opens summarize. The last call was refused. Every replica is busy.');
    const route = from('/reports', 'route');
    const both = {
        ...mockup(), refused: [refused(route, 'reports', 429, NOW - 1)],
        calls: [called(route, 'reports', 'report-workers', { capability: 'summarize', last: NOW - 5 })],
    };
    expect(said(both, 'route:/reports').more)
        .toBe('It opens summarize. A call was refused. Every replica is busy.');
});

test('a ConfigMap', () => {
    expect(said(mockup(), 'config:site')).toEqual({
        title: 'site gives values to collector and sensor.', more: 'Changing it does not restart them.',
    });
    expect(said(mockup(), 'config:limits').more).toBe('Changing it does not restart it.');
    expect(said(given({ config_maps: ['idle'] }), 'config:idle'))
        .toEqual({ title: 'No workload takes values from idle.', more: '' });
});

test('the doors', () => {
    const two = {
        ...mockup(),
        routes: ['/a', '/b'].map(address => ({ address, service: 'reports', capabilities: [] })),
    };
    const gateway = (connections: Connections) => said(connections, 'door:gateway');
    expect(gateway(two)).toEqual({ title: 'The gateway opens 2 Routes on port 8001.', more: '' });
    expect(gateway(mockup()).title).toBe('The gateway opens 1 Route on port 8001.');
    expect(gateway({ ...two, routes: [] }).title)
        .toBe('The gateway answers on port 8001, and has no Route to open.');
    expect(gateway(given())).toEqual({
        title: 'The gateway is off.', more: 'With it, HTTP clients could reach the Services.',
    });
    expect(said(mockup(), 'door:commands')).toEqual({
        title: 'The command interface answers at 127.0.0.1:5555.',
        more: 'The CLI, this console and the MCP server come in from here.',
    });
});

test('the clients', () => {
    expect(said(mockup(), 'client:mcp_server')).toEqual({
        title: 'An AI assistant calls the Services.',
        more: 'It goes through the command interface. Last seen 10 s ago.',
    });
    expect(said(mockup(), 'client:cli')).toEqual({
        title: 'The CLI talks to the command interface.',
        more: 'It can also call the Services. Not seen yet.',
    });
    expect(said(mockup(), 'client:web_interface')).toEqual({
        title: 'This console is a client too.',
        more: 'It reads the orchestrator, and can call the Services, through the command interface.',
    });
    expect(said(mockup(), 'client:http')).toEqual({
        title: 'HTTP clients come in through the gateway.',
        more: 'They reach only what a Route opens. Last seen 1 min ago.',
    });
    expect(said(given(), 'client:http').title)
        .toBe('HTTP clients cannot come in, as the gateway is off.');
    expect(said(given({ clients: [{ name: 'other', last: NOW }] }), 'client:other')).toEqual({
        title: 'Another client talks to the command interface.',
        more: 'It gives a name that is not known here. Last seen just now.',
    });
});

test('a part that is gone while it was pointed at', () => {
    for (const id of ['workload:x', 'service:x', 'route:x', 'config:x', 'client:x']) {
        expect(said(mockup(), id)).toEqual(said(mockup(), null));
    }
});

test('how long ago, in one unit', () => {
    expect([null, NOW, NOW - 9, NOW - 10, NOW - 75, NOW - 7300, NOW + 3].map(at => ago(at, NOW)))
        .toEqual(['Not seen yet', 'Now', 'Now', '10 s ago', '1 min ago', '2 h ago', 'Now']);
});

test('the count', () => {
    const count = (connections: Connections) => counted(connections);
    expect(count(mockup())).toBe('4 deployments, 2 jobs, 3 services');
    expect(count(given({ workloads: [aJob('one')] }))).toBe('1 job');
    expect(count(given())).toBe('Nothing here yet');
});

describe('the calls that ended with an error', () => {
    const calls = (changes: object, caller = nightly) =>
        report({ calls: [called(caller, 'store', 'publisher', changes)] }, [written('store', 'save')]);
    const more = (connections: Connections, node = 'workload:nightly-report') =>
        said(connections, node).more;

    test('from who called', () => {
        expect(said(calls(failed(1)), 'workload:nightly-report')).toEqual({
            title: 'nightly-report calls save of store.',
            more: 'A call to store failed: RuntimeError: no. Written in jobs.py, line 12.',
        });
        expect(more(calls(failed(5, 'Is it full?'))))
            .toMatch(/^5 calls failed, the last to store: Is it full\? Written/);
        expect(more(calls(expected(1))))
            .toMatch(/^A call to store ended with an expected error, no_courier: Nobody is free\. /);
        expect(more(calls(expected(4)))).toMatch(
            /^4 calls ended with expected errors, the last to store, no_courier: Nobody is free\. /);
    });

    test('of long ago are still told, failures first', () => {
        const old = { ...expected(2, 'late', 'Late', NOW - 900), ...failed(1, 'no', NOW - 900) };
        expect(more(calls(old))).toMatch(/^A call to store failed: no\. 2 calls ended with expected/);
    });

    test('an error without a message', () => {
        expect(more(calls(failed(1, '')))).toMatch(/^A call to store failed\. Written/);
        expect(more(calls(expected(1, 'late', ''))))
            .toMatch(/^A call to store ended with an expected error, late\. Written/);
    });

    test('from the Service that was called', () => {
        expect(more(calls(failed(3)), 'service:store')).toBe(
            '3 calls failed, the last of nightly-report: RuntimeError: no. Called by nightly-report.');
    });

    test('from the workload that was called, as the list has no Services', () => {
        expect(more(calls(failed(3), from('cli', 'client')), 'workload:publisher'))
            .toBe('3 calls failed, the last of the CLI: RuntimeError: no.');
    });

    test('from a Service that has been removed', () => {
        const gone = { ...calls(failed(1)), services: [] };
        expect(said(gone, 'service:store')).toEqual({
            title: 'store is not registered.',
            more: 'A call of nightly-report failed: RuntimeError: no. nightly-report calls it.',
        });
    });

    test('from a Route, a client and the gateway', () => {
        const route = {
            gateway: { host: '127.0.0.1', port: 8001 },
            routes: [{ address: '/save', service: 'store', capabilities: ['save'] }],
        };
        const http = { ...calls(failed(1), from('/save', 'route')), ...route };
        for (const node of ['route:/save', 'client:http', 'door:gateway']) {
            expect(more(http, node)).toContain('A call to store failed: RuntimeError: no.');
        }
        expect(more(calls(expected(1), from('cli', 'client')), 'client:cli'))
            .toContain('A call to store ended with an expected error, no_courier: Nobody is free.');
    });

    test('the note tells the failures of now, after what is refused', () => {
        const note = (connections: Connections) => mapNote(modelOf(connections));
        expect(note(calls(failed(1))))
            .toEqual({ note: 'A call of nightly-report to store failed', tone: 'bad' });
        const many = calls(failed(3));
        expect(note(many)).toEqual({ note: '3 calls of nightly-report to store failed', tone: 'bad' });
        expect(note({ ...many, refused: [refused(nightly, 'reports', 409)] }).note)
            .toBe('nightly-report could not reach reports');
        expect(note(calls(failed(1, 'no', NOW - 900)))).toEqual({});
        expect(note(calls(expected(3)))).toEqual({});
    });
});

test('the note tells what is refused, then what is missing', () => {
    const note = (connections: Connections) => mapNote(modelOf(connections));
    expect(note(mockup())).toEqual({});
    expect(note(report())).toEqual(
        { note: 'nightly-report calls archive, which is not registered', tone: 'bad' });
    const failing = report({
        refused: [refused(nightly, 'reports', 409)],
    });
    expect(note(failing))
        .toEqual({ note: 'nightly-report could not reach reports', tone: 'bad' });
    expect(note({ ...failing, refused: [...failing.refused, refused(nightly, 'archive', 404)] }))
        .toEqual({ note: 'nightly-report could not reach archive, and 1 more like it', tone: 'bad' });
});

test('a Service that only the clients call', () => {
    const map = (changes: Partial<Connections>) => given({
        services: [{ name: 'store', workload: 'publisher' }],
        workloads: [deployment('publisher', { capabilities: ['save'] })], ...changes,
    });
    expect(said(map({}), 'service:store').more).toBe('Nothing calls it.');
    expect(said(map({
        clients: [{ name: 'other', last: NOW }],
        calls: [
            called(from('mcp_server', 'client'), 'store', 'publisher'),
            called(from('other', 'client'), 'store', 'publisher'),
        ],
    }), 'service:store').more).toBe('Called by an AI assistant and another client.');
    expect(said(map({
        refused: [refused(from('cli', 'client'), 'store', 429, NOW)],
    }), 'service:store').more).toMatch(/^The CLI could not reach it\. /);
});
