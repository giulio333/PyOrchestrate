// Answers of `/api/connections`, small enough to say all of each in a test.
import type {
    CallerRef, ConnectedWorkload, Connections, MadeCalls, RefusedCalls, Workload, WrittenCall,
} from '../../api/types';
import { job, workload } from '../../timeline/fake';
import { mapModel } from './model';

export const NOW = 1000;

export function given(changes: Partial<Connections> = {}): Connections {
    return {
        instance: 'one', now: NOW, commands: 'tcp://127.0.0.1:5555', gateway: null,
        clients: [], routes: [], services: [], config_maps: [], workloads: [],
        calls: [], refused: [], ...changes,
    };
}

export const deployment = (
    name: string, changes: Partial<ConnectedWorkload> = {},
): ConnectedWorkload => ({
    name, type: 'deployment', classes: ['Agent'], capabilities: [], config_maps: [],
    written_calls: [], ...changes,
});

export const aJob = (name: string, changes: Partial<ConnectedWorkload> = {}) =>
    deployment(name, { type: 'job', ...changes });

export const written = (
    service: string | null, capability: string | null = null, line: number | null = 12,
    file = 'jobs.py',
): WrittenCall => ({ service, capability, file, line });

export const from = (name: string, kind: CallerRef['kind'] = 'workload'): CallerRef =>
    ({ kind, name });

export const called = (
    caller: CallerRef, service: string, target: string,
    changes: Partial<MadeCalls> = {},
): MadeCalls => ({
    from: caller, service, workload: target, capability: 'save',
    count: 1, last: NOW - 60, running: 0, expected: null, failed: null, ...changes,
});

export const failed = (count: number, message = 'RuntimeError: no', last = NOW - 60) =>
    ({ failed: { count, last, message } });

export const expected = (
    count: number, reason = 'no_courier', message = 'Nobody is free', last = NOW - 60,
) => ({ expected: { count, last, reason, message } });

export const refused = (
    caller: CallerRef, service: string, code: number, last = NOW - 60,
): RefusedCalls => ({ from: caller, service, count: 1, last, code });

/** The same workloads as `/api/workloads` tells them, with nothing going on. */
export const listed = ({ workloads }: Connections): Workload[] =>
    workloads.map(({ name, type }) => (type === 'job' ? job(name) : workload(name)));

export const modelOf = (connections: Connections, now = NOW) => mapModel({
    connections, workloads: listed(connections), runs: [], endedSeen: {}, now,
});

/** The orchestrator of the approved mockup. */
export const mockup = () => given({
    gateway: { host: '127.0.0.1', port: 8001 },
    clients: [
        { name: 'mcp_server', last: NOW - 10 }, { name: 'web_interface', last: NOW },
    ],
    routes: [{ address: '/reports', service: 'reports', capabilities: ['summarize'] }],
    services: [
        { name: 'reports', workload: 'report-workers' },
        { name: 'sensors', workload: 'sensor' }, { name: 'store', workload: 'publisher' },
    ],
    config_maps: ['limits', 'site'],
    workloads: [
        aJob('cleanup'),
        deployment('collector', {
            config_maps: ['site'],
            written_calls: [
                written('sensors', 'latest', 42, 'collector.py'),
                written('store', 'save', 48, 'collector.py'),
            ],
        }),
        aJob('nightly-report', { written_calls: [written('reports', 'summarize')] }),
        deployment('publisher', {
            capabilities: ['save'], config_maps: ['limits'],
            written_calls: [written('reports', 'summarize', 30, 'publisher.py')],
        }),
        deployment('report-workers', { capabilities: ['summarize'] }),
        deployment('sensor', { capabilities: ['latest'], config_maps: ['site'] }),
    ],
    calls: [
        called(from('collector'), 'sensors', 'sensor', { capability: 'latest', last: NOW - 1 }),
        called(from('collector'), 'store', 'publisher', { last: NOW - 1 }),
        called(from('publisher'), 'reports', 'report-workers', { capability: 'summarize' }),
        called(from('/reports', 'route'), 'reports', 'report-workers', {
            capability: 'summarize', running: 1,
        }),
    ],
});
