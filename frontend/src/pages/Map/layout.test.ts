import { describe, expect, test } from 'vitest';
import type { Connections } from '../../api/types';
import {
    aJob, called, deployment, from, given, mockup, modelOf, NOW, refused, written,
} from './fake';
import { type Box, type Layout, layout } from './layout';
import type { MapModel } from './model';

const measure = (text: string) => text.length * 8;
// A window of 1200 px with a scrollbar leaves 1105.
const WIDTHS = [1100, 1440, 1660];
const gateway = { host: '127.0.0.1', port: 8001 };
const LONG = 'n'.repeat(120);

const sixty = () => {
    const names = Array.from({ length: 60 }, (_, i) => `agent-${String(i).padStart(2, '0')}`);
    return given({
        gateway,
        routes: names.slice(0, 10).map(name =>
            ({ address: `/${name}`, service: name, capabilities: ['run'] })),
        services: names.slice(0, 40).map(name => ({ name, workload: name })),
        config_maps: ['a', 'b'],
        workloads: names.map((name, i) => deployment(name, {
            capabilities: ['run'], config_maps: i % 7 ? [] : ['a'],
            written_calls: [1, 9, 22].map(step => written(`agent-${String((i + step) % 40).padStart(2, '0')}`)),
        })),
    });
};

const many = (count: number) =>
    Array.from({ length: count }, (_, i) => deployment(`w-${String(i).padStart(2, '0')}`));

/** Two connected workloads and a list, before anything happens. */
const listing = (changes: Partial<Connections> = {}, more: Connections['workloads'] = []) => given({
    gateway, config_maps: ['unused', 'values'],
    routes: [{ address: '/a', service: 'store', capabilities: [] }],
    services: [{ name: 'store', workload: 'w-00' }, { name: 'sensors', workload: 'w-01' }],
    workloads: [
        ...many(14), deployment('taker', { config_maps: ['values'] }),
        aJob('old-job'), ...more,
    ],
    ...changes,
});

/** Calls found while it runs: from more columns of the list, and to names of run time. */
function calling(): Connections {
    const callers = ['w-02', 'w-03', 'w-05', 'w-06', 'w-09', 'old-job'];
    return listing({
        calls: callers.flatMap(name => [
            called(from(name), 'store', 'w-00'), called(from(name), 'sensors', 'w-01'),
        ]),
        refused: ['taker', ...callers].flatMap(name => ['archive', 'blocklist'].map(service =>
            refused(from(name), service, 404))),
    });
}

const CASES: Record<string, Connections> = {
    'one workload': given({ workloads: [deployment('only')] }),
    'the mockup': mockup(),
    'two Services on one workload': given({
        gateway,
        routes: ['/a', '/b', '/c'].map(address => ({ address, service: 'b', capabilities: [] })),
        services: ['a', 'b', 'c', 'd', 'e'].map(name => ({ name, workload: 'both' })),
        workloads: [
            deployment('both', { capabilities: ['run'] }),
            deployment('caller', { written_calls: [written('a'), written('b')] }),
        ],
    }),
    'a workload that calls its own Service': given({
        services: [{ name: 'self', workload: 'loop' }],
        workloads: [deployment('loop', { capabilities: ['run'], written_calls: [written('self')] })],
    }),
    '60 workloads': sixty(),
    'long names': given({
        gateway,
        routes: [{ address: `/${LONG}`, service: LONG, capabilities: [LONG] }],
        services: [{ name: LONG, workload: LONG }], config_maps: [LONG],
        workloads: [deployment(LONG, {
            capabilities: [LONG], config_maps: [LONG], written_calls: [written(`${LONG}-2`)],
        })],
    }),
    'no Routes': { ...mockup(), routes: [] },
    'the gateway off': { ...mockup(), gateway: null },
    'a Service of nobody and one that is not there': given({
        services: [{ name: 'empty', workload: 'gone' }],
        workloads: [deployment('caller', { written_calls: [written('missing')] })],
        clients: [{ name: 'other', last: NOW }],
    }),
    'a list under the columns, that calls while it runs': calling(),
    'nothing connected': given({
        gateway, config_maps: ['limits'], workloads: many(9),
        refused: [refused(from('w-04'), 'archive', 404)],
    }),
};

type Point = { x: number; y: number };

/** Points along a path made of M, H and C. */
function along(path: string, each = 32): Point[] {
    const points: Point[] = [];
    let at = { x: 0, y: 0 };
    for (const [, letter, rest] of path.matchAll(/([A-Z])([^A-Z]*)/g)) {
        const n = rest!.trim().split(/[ ,]+/).map(Number);
        const start = at;
        const ends = letter === 'H' ? [n[0]!, start.y] : n.slice(-2);
        at = { x: ends[0]!, y: ends[1]! };
        if (letter === 'M') continue;
        const [a, b] = letter === 'C'
            ? [{ x: n[0]!, y: n[1]! }, { x: n[2]!, y: n[3]! }] : [start, at];
        for (let i = 0; i <= each; i += 1) {
            const [t, u] = [i / each, 1 - i / each];
            const mix = (axis: 'x' | 'y') => u ** 3 * start[axis] + 3 * u * u * t * a[axis]
                + 3 * u * t * t * b[axis] + t ** 3 * at[axis];
            points.push({ x: mix('x'), y: mix('y') });
        }
    }
    return points;
}

const overlap = (a: Box, b: Box) => a.x < b.x + b.width && b.x < a.x + a.width
    && a.y < b.y + b.height && b.y < a.y + a.height;
const holds = (box: Box, { x, y }: Point) =>
    x > box.x && x < box.x + box.width && y > box.y && y < box.y + box.height;
const boxesOf = ({ boxes }: Layout, kind: string) =>
    Object.entries(boxes).filter(([id]) => id.startsWith(`${kind}:`));

describe.each(Object.entries(CASES))('%s', (_, connections) => {
    const model = modelOf(connections);

    test.each(WIDTHS)('fits in %i px, nothing over anything else', width => {
        const { boxes, height } = layout(model, width, measure);
        const all = Object.entries(boxes);
        for (const [id, box] of all) {
            expect(box.x, id).toBeGreaterThanOrEqual(0);
            expect(box.x + box.width, id).toBeLessThanOrEqual(width);
            expect(box.y, id).toBeGreaterThanOrEqual(0);
            expect(box.y + box.height, id).toBeLessThanOrEqual(height);
        }
        const over = all.flatMap(([a, one], i) => all.slice(i + 1)
            .filter(([, other]) => overlap(one, other)).map(([b]) => `${a} ${b}`));
        expect(over).toEqual([]);
    });

    test.each(WIDTHS)('tells what is inside from what is outside, in %i px', width => {
        const placed = layout(model, width, measure);
        const { orchestrator: box, boxes } = placed;
        for (const [, client] of boxesOf(placed, 'client')) {
            expect(client.x + client.width).toBeLessThan(box.x);
        }
        for (const id of ['door:gateway', 'door:commands']) {
            expect(boxes[id]!.x + boxes[id]!.width / 2).toBeCloseTo(box.x);
        }
        for (const [id, inner] of Object.entries(boxes)) {
            if (/^(client|door):/.test(id)) continue;
            expect(inner.x, id).toBeGreaterThan(box.x);
            expect(inner.x + inner.width, id).toBeLessThan(box.x + box.width);
            expect(inner.y, id).toBeGreaterThan(box.y);
            expect(inner.y + inner.height, id).toBeLessThan(box.y + box.height);
        }
    });

    test.each(WIDTHS)('every line has a way that crosses no Service, in %i px', width => {
        const placed = layout(model, width, measure);
        const services = boxesOf(placed, 'service');
        for (const line of model.lines) {
            const points = along(placed.lines[line.id]!.path);
            const crossed = services.filter(([, box]) => points.some(point => holds(box, point)));
            expect(crossed.map(([id]) => id), line.id).toEqual([]);
            expect(points.every(({ x }) => x >= 0 && x <= width), line.id).toBe(true);
        }
    });

    test.each(WIDTHS)('a call crosses nothing that is written, in %i px', width => {
        const placed = layout(model, width, measure);
        const { list, boxes } = placed;
        const written = Object.entries(boxes).filter(([id]) => /^(workload|config):/.test(id));
        if (list) written.push(['title', { x: list.x, y: list.y, width: 180, height: 24 }]);
        for (const line of model.lines.filter(item => item.kind === 'call')) {
            const points = along(placed.lines[line.id]!.path);
            const crossed = written.filter(([id, box]) => id !== line.from
                && points.some(point => holds(box, point)));
            expect(crossed.map(([id]) => id), line.id).toEqual([]);
        }
    });

    test('calls of one Service end at the same point, on its left', () => {
        const placed = layout(model, 1440, measure);
        const ends = new Map<string, Set<string>>();
        for (const line of model.lines.filter(item => item.kind === 'call' || item.kind === 'open')) {
            const { x, y } = along(placed.lines[line.id]!.path).at(-1)!;
            const box = placed.boxes[line.to]!;
            expect(x).toBeLessThan(box.x);
            expect(box.x - x).toBeLessThan(16);
            expect(y).toBeCloseTo(box.y + box.height / 2);
            ends.set(line.to, (ends.get(line.to) ?? new Set()).add(`${x} ${y}`));
        }
        expect([...ends.values()].every(found => found.size === 1)).toBe(true);
    });
});

test('has the proportions of the mockup', () => {
    const { boxes, height, columns } = layout(modelOf(mockup()), 1440, measure);
    const middle = (id: string) => {
        const { x, y, width: w, height: h } = boxes[id]!;
        return [Math.round(x + w / 2), Math.round(y + h / 2)];
    };
    expect(middle('door:gateway')[0]).toBe(230);
    expect(middle('route:/reports')).toEqual([440, 158]);
    expect(middle('service:reports')).toEqual([730, 158]);
    expect(middle('service:store')).toEqual([730, 246]);
    expect(boxes['workload:sensor']!.x).toBe(894);
    expect(middle('config:site')[0]).toBe(1330);
    expect(columns.map(item => item.title))
        .toEqual(['Routes', 'Services', 'Workloads', 'ConfigMaps']);
    expect(height).toBe(718);
});

test('the gateway is level with its only Route, however close the rows are', () => {
    const connections = sixty();
    const { boxes } = layout(
        modelOf({ ...connections, routes: connections.routes.slice(0, 1) }), 1440, measure);
    const middle = ({ y, height }: Box) => y + height / 2;
    expect(middle(boxes['door:gateway']!)).toBe(middle(boxes['route:/agent-00']!));
});

test('leaves out the columns with nothing in them', () => {
    const titles = (connections: Connections) =>
        layout(modelOf(connections), 1440, measure).columns.map(item => item.title);
    expect(titles(CASES['one workload']!)).toEqual([]);
    expect(titles(CASES['no Routes']!)).toEqual(['Services', 'Workloads', 'ConfigMaps']);
});

test('what happens moves nothing', () => {
    const quiet = { ...mockup(), calls: [], clients: [] };
    const busy = {
        ...mockup(),
        clients: [{ name: 'other', last: NOW }],
        refused: [refused(from('nightly-report'), 'reports', 409)],
        calls: [called(from('mcp_server', 'client'), 'sensors', 'sensor', { running: 1 })],
    };
    const [before, after] = [quiet, busy]
        .map(item => layout(modelOf(item), 1440, measure)) as [Layout, Layout];
    expect(after).toMatchObject({ boxes: before.boxes, lines: before.lines, stems: before.stems });
    const states = (model: MapModel): MapModel => ({
        ...model, lines: model.lines.map(line => ({ ...line, state: 'live', code: null })),
    });
    expect(layout(states(modelOf(quiet)), 1440, measure)).toEqual(before);
});

describe('what is not connected', () => {
    const placed = (connections: Connections) => layout(modelOf(connections), 1440, measure);
    const before = placed(listing());

    test('is in a list under the columns, with their number', () => {
        const { list, boxes } = before;
        expect(list!.count).toBe(14);
        expect(list!.x).toBe(before.orchestrator.x + 60);
        const lowest = Math.max(...['workload:taker', 'config:values', 'door:commands']
            .map(id => boxes[id]!.y + boxes[id]!.height));
        expect(list!.y).toBeGreaterThan(lowest);
        expect(boxes['workload:w-02']).toMatchObject({ x: list!.x, height: 52 });
        expect(new Set(boxesOf(before, 'workload').map(([, box]) => box.x)).size).toBe(5);
    });

    test('has no list where there is nothing to put in it', () => {
        expect(placed(CASES['60 workloads']!).list).not.toBeNull();
        expect(placed(CASES['a workload that calls its own Service']!).list).toBeNull();
    });

    test('takes the place of the columns with nothing connected, beside the doors', () => {
        const { list, boxes, columns } = placed(CASES['nothing connected']!);
        const { x, y, width } = boxes['door:commands']!;
        expect(columns).toEqual([]);
        expect(list!.y).toBeLessThan(y);
        expect(list!.x).toBeGreaterThan(x + width);
    });

    test.each<[string, Partial<Connections>]>([
        ['a client seen for the first time', { clients: [{ name: 'other', last: NOW }] }],
        ['a refused call to a name of run time', {
            refused: [refused(from('w-00'), 'archive', 404), refused(from('w-03'), 'missing', 404)],
        }],
        ['calls that are in no code', {
            calls: [called(from('w-03'), 'store', 'w-00', { running: 1 }),
                called(from('old-job'), 'sensors', 'w-01')],
        }],
        ['a long name, with a call of the columns', {
            refused: [refused(from('w-03'), LONG, 404), refused(from('taker'), LONG, 404)],
        }],
        ['all of them', calling()],
    ])('does not move for %s', (_, changes) => {
        const after = placed(listing(changes));
        expect(after.boxes).toMatchObject(before.boxes);
        expect(after.list).toEqual(before.list);
        expect(after).toMatchObject({ lines: before.lines, stems: before.stems });
    });

    test('a long name of run time bends no line where there is no list either', () => {
        const own = CASES['a workload that calls its own Service']!;
        const [quiet, busy] = [own, { ...own, refused: [refused(from('loop'), LONG, 404)] }].map(placed);
        expect(quiet!.list).toBeNull();
        expect(busy!.boxes).toMatchObject(quiet!.boxes);
        expect(busy!.stems).toEqual(quiet!.stems);
        const { path } = busy!.lines[`workload:loop>service:${LONG}`]!;
        expect(along(path).at(-1)!.x).toBeCloseTo(busy!.boxes[`service:${LONG}`]!.x - 11);
    });

    test('a Job that starts moves nothing but Jobs', () => {
        const { boxes } = placed(listing({}, [aJob('a-new-job'), aJob('z-new-job')]));
        const { 'workload:old-job': _, ...others } = before.boxes;
        expect(boxes).toMatchObject(others);
    });

    test('a connected Job that starts moves no other row of the columns', () => {
        const { boxes } = placed(listing({}, [aJob('job', { written_calls: [written('store')] })]));
        for (const id of ['workload:w-00', 'workload:w-01', 'workload:taker', 'config:values']) {
            expect(boxes[id]).toEqual(before.boxes[id]);
        }
    });

    test('the Jobs that are not drawn are told under it, over the names of run time', () => {
        const model = { ...modelOf(calling()), olderJobs: 3 };
        const { older, boxes, list } = layout(model, 1440, measure);
        expect(older!.x).toBe(list!.x);
        expect(older!.y).toBeGreaterThan(boxes['workload:old-job']!.y + 52);
        expect(older!.y + 24).toBeLessThan(boxes['service:archive']!.y);
    });
});

test('a workload called null keeps its lines', () => {
    const model = modelOf(given({
        workloads: [deployment('null', { written_calls: [written('missing')] })],
    }));
    const { lines, boxes } = layout(model, 1440, measure);
    const { y, height } = boxes['workload:null']!;
    expect(along(lines[model.lines.find(line => line.kind === 'call')!.id]!.path)[0]!.y)
        .toBeCloseTo(y + height / 2);
});

test('says where the Jobs that are not drawn are told', () => {
    const model = modelOf(mockup());
    expect(layout(model, 1440, measure).older).toBeNull();
    const placed = layout({ ...model, olderJobs: 3 }, 1440, measure);
    const last = placed.boxes['workload:cleanup']!;
    expect(placed.older!.y).toBeGreaterThan(last.y + last.height);
    expect(placed.older!.y).toBeLessThan(placed.orchestrator.y + placed.orchestrator.height - 20);
});

test('places 60 workloads and their lines at once', () => {
    const model = modelOf(sixty());
    expect(model.lines.length).toBeGreaterThan(200);
    layout(model, 1440, measure);
    const start = performance.now();
    layout(model, 1440, measure);
    expect(performance.now() - start).toBeLessThan(20);
});
