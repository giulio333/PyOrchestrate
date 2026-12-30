import { expect, test } from 'vitest';
import type { Connections } from '../../api/types';
import type { Failure } from '../headline';
import { deployment, given, listed, mockup, modelOf, NOW, written } from './fake';
import { layout } from './layout';
import { partsOf } from './parts';

const parts = (connections: Connections, failures: Failure[] = []) => {
    const model = modelOf(connections);
    return partsOf(model, layout(model, 1440, text => text.length * 8), {
        connections, workloads: listed(connections), runs: [], failures, now: NOW,
    });
};
const part = (connections: Connections, id: string) =>
    parts(connections).find(item => item.id === id);

test('go from left to right, each column from the top', () => {
    expect(parts(mockup()).map(item => item.called)).toEqual([
        'HTTP clients', 'AI assistant', 'CLI', 'This console', 'Gateway', 'Command interface',
        'Route /reports', 'Service reports', 'Service store', 'Service sensors',
        'Deployment report-workers', 'Deployment publisher', 'Deployment sensor',
        'Deployment collector', 'Job cleanup', 'Job nightly-report', 'ConfigMap limits',
        'ConfigMap site',
    ]);
});

test('say what there is to know at a glance', () => {
    expect(part(mockup(), 'client:mcp_server')).toMatchObject({ more: 'MCP, 10 s ago', off: false });
    expect(part(mockup(), 'client:cli')).toMatchObject({ more: 'Not seen yet', off: true });
    expect(part(mockup(), 'door:gateway')).toMatchObject({ more: ':8001', off: false });
    expect(part(given(), 'door:gateway')).toMatchObject({ more: 'Off', off: true });
    expect(part(mockup(), 'door:commands')?.more).toBe(':5555');
    expect(part(given({ commands: 'ipc:///tmp/commands' }), 'door:commands')?.more)
        .toBe('ipc:///tmp/commands');
    expect(part(mockup(), 'workload:sensor'))
        .toMatchObject({ more: '×1 Agent', mark: { desired: 1, ready: 1 } });
    expect(part(mockup(), 'workload:cleanup')).toMatchObject({ more: 'Job, running' });
});

test('a Deployment that keeps failing says so in place of its class', () => {
    const of = (failing: boolean) =>
        parts(mockup(), [{ name: 'sensor', at: NOW, reason: 'boom', failing }])
            .find(item => item.id === 'workload:sensor');
    expect(of(true)).toMatchObject({ more: '×1 Failing', bad: true });
    expect(of(false)).toMatchObject({ more: '×1 Agent', bad: false });
});

test('a Service that leads nowhere says so', () => {
    const connections = given({
        services: [{ name: 'empty', workload: 'gone' }],
        workloads: [deployment('caller', { written_calls: [written('missing')] })],
    });
    expect(part(connections, 'service:empty')).toMatchObject({ more: 'No workload', off: false });
    expect(part(connections, 'service:missing')).toMatchObject({ more: 'Not registered', off: true });
});

test('a workload opens its page, whatever its name', () => {
    const connections = given({ workloads: [deployment('a/b c')] });
    expect(part(connections, 'workload:a/b c')?.href).toBe('/workloads/a%2Fb%20c');
});
