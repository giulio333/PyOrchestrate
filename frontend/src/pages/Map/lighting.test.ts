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

const ANYONE = ['client:cli', 'client:mcp_server', 'door:commands'];

test('a Service and its workload are one', () => {
    expect(lights('service:store').nodes).toEqual([
        'client:cli', 'client:mcp_server', 'config:limits', 'door:commands', 'service:reports',
        'service:store', 'workload:collector', 'workload:publisher', 'workload:report-workers',
    ]);
    expect(lights('service:store').lines).toContain('workload:publisher>service:reports');
    expect(lights('workload:publisher')).toEqual(lights('service:store'));
});

test('a Service also shows who can call it, and by which door', () => {
    const { nodes, lines } = lights('service:sensors');
    expect(lines).toEqual(expect.arrayContaining(
        ['client:cli>service:sensors', 'client:cli>door:commands']));
    expect(nodes).toEqual(expect.arrayContaining(ANYONE));
});

test('a Route, and the door it is behind', () => {
    expect(lights('route:/reports')).toEqual({
        lines: ['door:gateway>route:/reports', 'route:/reports>service:reports'],
        nodes: ['door:gateway', 'route:/reports', 'service:reports', 'workload:report-workers'],
    });
});

test('an assistant, through the command interface to the Services', () => {
    const { nodes, lines } = lights('client:mcp_server');
    expect(lines).toEqual([
        'client:mcp_server>door:commands', 'client:mcp_server>service:reports',
        'client:mcp_server>service:sensors', 'client:mcp_server>service:store',
    ]);
    expect(nodes).toEqual([
        'client:mcp_server', 'door:commands', 'service:reports', 'service:sensors',
        'service:store', 'workload:publisher', 'workload:report-workers', 'workload:sensor',
    ]);
});

test('the command interface, and everyone behind it', () => {
    const { nodes, lines } = lights('door:commands');
    expect(nodes).toEqual(expect.arrayContaining(
        ['client:cli', 'client:mcp_server', 'client:web_interface', 'service:sensors']));
    expect(lines).toContain('client:cli>service:sensors');
});

test('what a workload calls does not bring its other callers', () => {
    expect(lights('workload:collector').nodes).not.toContain('door:commands');
});

test('a workload that calls itself', () => {
    const own = modelOf({
        ...mockup(), calls: [called(from('publisher'), 'store', 'publisher')],
    });
    expect([...lit(own, 'service:store').lines]).toContain('workload:publisher>service:store');
});
