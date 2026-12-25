import { expect, test } from 'vitest';
import { called, from, mockup, modelOf } from './fake';
import { lit } from './lighting';

const model = modelOf(mockup());
const lights = (node: string) => {
    const { nodes, lines } = lit(model, node);
    return { nodes: [...nodes].sort(), lines: [...lines].sort() };
};

test('a caller, what it calls and who answers', () => {
    expect(lights('workload:collector')).toEqual({
        lines: [
            'config:site>workload:collector', 'workload:collector>service:sensors',
            'workload:collector>service:store',
        ],
        nodes: [
            'config:site', 'service:sensors', 'service:store', 'workload:collector',
            'workload:publisher', 'workload:sensor',
        ],
    });
});

test('a Service and its workload are one', () => {
    expect(lights('service:store').nodes).toEqual([
        'config:limits', 'service:reports', 'service:store', 'workload:collector',
        'workload:publisher', 'workload:report-workers',
    ]);
    expect(lights('service:store').lines).toContain('workload:publisher>service:reports');
});

test('a direct call is not of the Service that it goes around', () => {
    expect(lights('service:store').lines.filter(id => id.startsWith('client:'))).toEqual([]);
});

test('a Route, and the door it is behind', () => {
    expect(lights('route:/reports')).toEqual({
        lines: ['door:gateway>route:/reports', 'route:/reports>service:reports'],
        nodes: ['door:gateway', 'route:/reports', 'service:reports', 'workload:report-workers'],
    });
});

test('an assistant, through the command interface to the agents', () => {
    const { nodes, lines } = lights('client:mcp_server');
    expect(lines).toEqual([
        'client:mcp_server>door:commands', 'client:mcp_server>workload:publisher',
        'client:mcp_server>workload:report-workers', 'client:mcp_server>workload:sensor',
    ]);
    expect(nodes).toEqual([
        'client:mcp_server', 'door:commands', 'workload:publisher', 'workload:report-workers',
        'workload:sensor',
    ]);
});

test('the command interface, and everyone behind it', () => {
    const { nodes, lines } = lights('door:commands');
    expect(nodes).toEqual(expect.arrayContaining(
        ['client:cli', 'client:mcp_server', 'client:web_interface', 'workload:sensor']));
    expect(lines).toContain('client:cli>workload:sensor');
    expect(nodes.some(id => id.startsWith('service:'))).toBe(false);
});

test('a workload also shows who can call it directly, and by which door', () => {
    const { nodes, lines } = lights('workload:sensor');
    expect(lines).toEqual(expect.arrayContaining(
        ['client:cli>workload:sensor', 'client:cli>door:commands']));
    expect(nodes).toEqual(expect.arrayContaining(['client:cli', 'door:commands']));
});

test('a workload that calls itself', () => {
    const own = modelOf({
        ...mockup(), calls: [called(from('publisher'), 'store', 'publisher')],
    });
    expect([...lit(own, 'service:store').lines]).toContain('workload:publisher>service:store');
});
