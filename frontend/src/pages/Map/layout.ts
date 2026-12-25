// Where the parts of the map go, and the way of each line between them, in pixels.
import type { Line, MapModel, NodeId, Row } from './model';

export interface Box { x: number; y: number; width: number; height: number }
interface Point { x: number; y: number }

/** How wide a text comes out, in the type of what it is written on. */
export type Measure = (text: string, style: 'pill' | 'route' | 'name') => number;

export interface Layout {
    height: number;
    orchestrator: Box;
    /** `x` is the middle of the column. */
    columns: { title: 'Routes' | 'Services' | 'Workloads' | 'ConfigMaps'; x: number }[];
    boxes: Record<NodeId, Box>;
    /** The bars between a workload and its Services. */
    stems: { workload: string; path: string }[];
    lines: Record<string, { path: string; label: Point }>;
    /** Where the Jobs that are not drawn are told. */
    older: Point | null;
}

export const DOORS = { gateway: 'Gateway', commands: 'Command interface' } as const;

/** Half of a ring. */
export const RING = 26;
const FIRST_ROW = 114;
const ROW = 112;
/** With more rows than these they get closer. */
const AIRY_ROWS = 12;
const CLOSE_ROW = 92;
/** Between two Services of one workload. */
const SERVICE_STEP = 40;
const PILL = { height: 30, padding: 24 };
const ROUTE = { height: 32, padding: 24, step: 48, most: 200 };
const CONFIG = { height: 38, padding: 28, step: 56 };
const DOOR = { height: 48, padding: 28 };
const WORKLOAD = { height: 76, text: 66, least: 210 };
const CLIENT = { width: 104, height: 44, step: 76 };
/** From the gateway down to the first client of the command interface. */
const CLIENTS_BELOW = 180;
/** The head of an arrow takes this from the end of a line. */
const HEAD = 11;

const round = (value: number) => Math.round(value * 10) / 10;
const middle = ({ y, height }: Box) => y + height / 2;
const right = ({ x, width }: Box) => x + width;
const around = (x: number, y: number, width: number, height: number): Box =>
    ({ x: x - width / 2, y: y - height / 2, width, height });
const clamp = (value: number, least: number, most: number) =>
    Math.max(least, Math.min(value, most));

/** The middles of the columns: what is right of the doors is shared among them. */
function columnsOf(width: number) {
    const door = Math.max(230, width * 0.16);
    const at = (part: number) => Math.round(door + (width - door) * part);
    return { door, route: at(0.1736), service: at(0.4132), ring: at(0.5702), config: at(0.9091) };
}

type Columns = ReturnType<typeof columnsOf>;

interface Placed { middle: number; half: number }

/** A Job that starts, or a call, adds a row below: it is not to draw the others closer. */
function placeRows(rows: Row[], steady: number): { rows: Placed[]; bottom: number } {
    const step = steady > AIRY_ROWS ? CLOSE_ROW : ROW;
    let top = FIRST_ROW;
    const placed = rows.map(({ services }) => {
        const extra = SERVICE_STEP * Math.max(0, services.length - 1);
        const found = { middle: top + (step + extra) / 2, half: (PILL.height + extra) / 2 };
        top += step + extra;
        return found;
    });
    return { rows: placed, bottom: top };
}

/** Put each where it wants to be, or as close below as the one before leaves. */
function stack<T extends { at: number }>(items: T[], step: number): (T & { y: number })[] {
    let free = -Infinity;
    return [...items].sort((a, b) => a.at - b.at).map(item => {
        const y = Math.max(item.at, free);
        free = y + step;
        return { ...item, y };
    });
}

/** Everything the boxes are made from; `lines` only tells what is declared. */
function placeBoxes(model: MapModel, columns: Columns, width: number, measure: Measure) {
    const boxes: Record<NodeId, Box> = {};
    const { rows, bottom } = placeRows(model.rows, model.steady);
    const doorHalf = (measure(DOORS.commands, 'pill') + DOOR.padding) / 2;

    const serviceMost = 2 * Math.min(110, columns.ring - RING - 20 - columns.service);
    model.rows.forEach(({ services }, i) => services.forEach(({ name }, j) => {
        const y = rows[i]!.middle + (j - (services.length - 1) / 2) * SERVICE_STEP;
        const wide = Math.min(measure(name, 'pill') + PILL.padding, serviceMost);
        boxes[`service:${name}`] = around(columns.service, y, wide, PILL.height);
    }));

    // A ConfigMap goes by its first workload: a Job that ends does not move it.
    const rowOf = new Map<NodeId, number>(model.rows.flatMap(({ workload }, i) =>
        (workload === null ? [] : [[`workload:${workload}`, i] as const])));
    const firstUser = (name: string) => Math.min(...model.lines
        .filter(line => line.from === `config:${name}`)
        .map(line => rows[rowOf.get(line.to)!]!.middle));
    const lowest = (rows[model.steady - 1] ?? rows[0])?.middle ?? FIRST_ROW;
    const configMost = Math.min(180, width * 0.13);
    const configWidth = (name: string) =>
        Math.min(measure(name, 'pill') + CONFIG.padding, configMost);
    const configX = Math.min(columns.config,
        width - 40 - Math.max(0, ...model.configMaps.map(configWidth)) / 2);
    const configs = stack(model.configMaps.map(name => {
        const at = firstUser(name);
        return { name, at: at === Infinity ? lowest : at };
    }), CONFIG.step);
    for (const { name, y } of configs) {
        boxes[`config:${name}`] = around(configX, y, configWidth(name), CONFIG.height);
    }

    const ringLeft = columns.ring - RING;
    const end = Math.min(width - 32, ...configs.map(({ name }) => boxes[`config:${name}`]!.x - 60));
    model.rows.forEach(({ workload }, i) => {
        if (workload === null) return;
        const wide = clamp(measure(workload, 'name') + WORKLOAD.text + 8,
            WORKLOAD.least, end - ringLeft);
        boxes[`workload:${workload}`] = {
            x: ringLeft, y: rows[i]!.middle - WORKLOAD.height / 2,
            width: Math.min(wide, end - ringLeft), height: WORKLOAD.height,
        };
    });

    const routeMost = Math.min(ROUTE.most, 2 * (columns.route - columns.door - doorHalf - 12));
    const target = (route: string) => {
        const line = model.lines.find(item => item.from === `route:${route}` && item.kind === 'call');
        return line ? middle(boxes[line.to]!) : rows[0]!.middle;
    };
    const routes = stack(model.routes.map(name => ({ name, at: target(name) })), ROUTE.step);
    for (const { name, y } of routes) {
        const wide = Math.min(measure(name, 'route') + ROUTE.padding, routeMost);
        boxes[`route:${name}`] = around(columns.route, y, wide, ROUTE.height);
    }

    const last = placeOutside(boxes, model, columns, {
        first: rows[0]?.middle ?? FIRST_ROW, routes: routes.map(item => item.y), measure,
    });
    const lower = Math.max(bottom + (model.olderJobs ? 40 : 0), last,
        ...[...routes, ...configs].map(({ y }) => y + 40));
    return { boxes, rows, rowOf, configX, bottom, lower };
}

/** The clients and the doors. Their places depend on the Routes only. */
function placeOutside(
    boxes: Record<NodeId, Box>, model: MapModel, { door }: Columns,
    { first, routes, measure }: { first: number; routes: number[]; measure: Measure },
): number {
    const mean = routes.reduce((sum, y) => sum + y, 0) / routes.length;
    const gateway = routes.length ? clamp(mean, first, first + ROW) : first;
    const client = (id: NodeId, y: number) => {
        boxes[id] = { x: 0, y: y - CLIENT.height / 2, width: CLIENT.width, height: CLIENT.height };
    };
    const [http, ...others] = model.clients;
    client(http!.id, gateway);
    others.forEach(({ id }, i) => client(id, gateway + CLIENTS_BELOW + i * CLIENT.step));
    const put = (name: keyof typeof DOORS, y: number) => {
        boxes[`door:${name}`] = around(
            door, y, measure(DOORS[name], 'pill') + DOOR.padding, DOOR.height);
    };
    put('gateway', gateway);
    // By the second of the three that are always there, so that a fourth moves nothing.
    put('commands', gateway + CLIENTS_BELOW + CLIENT.step);
    return gateway + CLIENTS_BELOW + (others.length - 1) * CLIENT.step + 60;
}

/** A path under way, that knows where it is. */
class Way {
    readonly #parts: string[];
    #at: Point;
    #label: Point;

    constructor(x: number, y: number) {
        this.#at = { x, y };
        this.#label = this.#at;
        this.#parts = [`M${round(x)} ${round(y)}`];
    }

    /** Straight on, or nothing if it is already there. */
    across(x: number): this {
        if (round(x) !== round(this.#at.x)) this.#parts.push(`H${round(x)}`);
        this.#at = { x, y: this.#at.y };
        return this;
    }

    curve(a: Point, b: Point, to: Point): this {
        this.#parts.push(`C${[a, b, to].map(({ x, y }) => `${round(x)} ${round(y)}`).join(' ')}`);
        this.#at = to;
        return this;
    }

    /** To another height, leaving and arriving level; straight at the same one. */
    slope(x: number, y: number): this {
        if (round(y) === round(this.#at.y)) return this.across(x);
        const { x: x0, y: y0 } = this.#at;
        const half = (x0 + x) / 2;
        return this.curve({ x: half, y: y0 }, { x: half, y }, { x, y });
    }

    /** Out to the left by `reach`, and back at another height. */
    around(reach: number, y: number): this {
        const { x, y: y0 } = this.#at;
        return this.curve({ x: x - reach, y: y0 }, { x: x - reach, y }, { x, y });
    }

    label(x: number, y: number): this {
        this.#label = { x: round(x), y: round(y) };
        return this;
    }

    get done() {
        return { path: this.#parts.join(''), label: this.#label };
    }
}

interface Ground {
    boxes: Record<NodeId, Box>;
    columns: Columns;
    row: (id: NodeId) => Placed;
    /** Left of every Service, and right of every Route: lines turn in between. */
    before: number;
    after: number;
    /** Between the doors and the Routes. */
    entrance: number;
}

/** What a workload calls leaves its ring one above the other, without crossing. */
function leaving(lines: Line[], boxes: Record<NodeId, Box>): Map<string, { i: number; of: number }> {
    const byCaller = new Map<NodeId, Line[]>();
    for (const line of lines) {
        if (line.kind !== 'call' || !line.from.startsWith('workload:')) continue;
        byCaller.set(line.from, [...byCaller.get(line.from) ?? [], line]);
    }
    const places = new Map<string, { i: number; of: number }>();
    for (const [from, own] of byCaller) {
        const y = middle(boxes[from]!);
        const height = (line: Line) => middle(boxes[line.to]!);
        const isBelow = (line: Line) => Number(height(line) > y);
        own.sort((a, b) => isBelow(a) - isBelow(b) || height(b) - height(a));
        own.forEach((line, i) => places.set(line.id, { i, of: own.length }));
    }
    return places;
}

function callOfWorkload(line: Line, ground: Ground, { i, of }: { i: number; of: number }) {
    const { boxes, columns, before, after, row } = ground;
    const own = row(line.from);
    const service = boxes[line.to]!;
    const to = middle(service);
    // Under its own Services, or straight from the ring if it has none.
    const served = own.half > 0;
    const step = Math.min(served ? 8 : 12, 30 / Math.max(1, of - 1));
    const y = served
        ? own.middle + own.half + 12 + i * step : own.middle + (i - (of - 1) / 2) * step;
    const way = served
        ? new Way(columns.ring - 20, own.middle + 22).slope(columns.ring - 90, y)
        : new Way(columns.ring - RING - 8, y);
    const room = Math.max(40, (before - after - 14) * 4 / 3);
    const reach = 40 + (room - 40) * (1 - Math.exp(-Math.abs(to - y) / 350));
    return way.across(before).around(reach, to).across(service.x - HEAD)
        .label(before - reach * 0.75, (y + to) / 2).done;
}

function callOfRoute(line: Line, { boxes, before, after }: Ground) {
    const [route, service] = [boxes[line.from]!, boxes[line.to]!];
    const [y, to] = [middle(route), middle(service)];
    return new Way(right(route) + 8, y).across(after).slope(before, to).across(service.x - HEAD)
        .label((after + before) / 2, (y + to) / 2).done;
}

/** Between two rows, so as not to seem to pass through a Service. */
function direct(line: Line, { boxes, columns, before, after, row }: Ground) {
    const door = boxes['door:commands']!;
    const own = row(line.to);
    const y = own.middle - Math.max(own.half, PILL.height / 2) - 27;
    const x = columns.ring - RING;
    const tip = { x: x - 1, y: own.middle - RING - 1 };
    return new Way(right(door), middle(door)).across(after).slope(before, y).across(x - 18)
        .curve({ x: x - 9, y }, { x: tip.x - 8, y: tip.y - 8 }, tip)
        .label((after + before) / 2, (middle(door) + y) / 2).done;
}

function through(line: Line, { boxes, entrance }: Ground) {
    const [from, to] = [boxes[line.from]!, boxes[line.to]!];
    const [y, end] = [middle(from), middle(to)];
    const way = new Way(right(from) + (line.from.startsWith('client:') ? 8 : 0), y);
    return (line.from.startsWith('client:')
        ? way.slope(to.x - HEAD, end) : way.slope(entrance, end).across(to.x - 6)).done;
}

function values(line: Line, { boxes }: Ground) {
    const [config, workload] = [boxes[line.from]!, boxes[line.to]!];
    return new Way(config.x - 6, middle(config)).slope(right(workload) + 8, middle(workload)).done;
}

function wayOf(line: Line, ground: Ground, places: Map<string, { i: number; of: number }>) {
    if (line.kind === 'values') return values(line, ground);
    if (line.kind === 'direct') return direct(line, ground);
    if (line.kind === 'way') return through(line, ground);
    const place = places.get(line.id);
    return place ? callOfWorkload(line, ground, place) : callOfRoute(line, ground);
}

/**
 * The same model in the same width always comes out the same, whatever goes on: only
 * names and what is declared count. Nothing is scaled, so the text stays as it is.
 */
export function layout(model: MapModel, width: number, measure: Measure): Layout {
    const columns = columnsOf(width);
    const { boxes, rows, rowOf, configX, bottom, lower } =
        placeBoxes(model, columns, width, measure);
    const lefts = (kind: string) => Object.entries(boxes)
        .filter(([id]) => id.startsWith(`${kind}:`)).map(([, box]) => box);
    const door = right(boxes['door:commands']!);
    const routes = lefts('route');
    const ground: Ground = {
        boxes, columns,
        row: id => {
            const i = rowOf.get(id)!;
            return { middle: rows[i]!.middle, half: model.rows[i]!.services.length ? rows[i]!.half : 0 };
        },
        before: Math.min(columns.ring - 100, ...lefts('service').map(box => box.x - HEAD)),
        after: Math.max(door, ...routes.map(box => right(box) + 8)),
        entrance: Math.min(columns.route, ...routes.map(box => box.x - 6)),
    };
    const places = leaving(model.lines, boxes);
    const height = Math.round(lower + 24);
    const titles = [
        { title: 'Routes', x: columns.route, shown: model.routes.length > 0 },
        { title: 'Services', x: columns.service, shown: model.rows.some(row => row.services.length) },
        { title: 'Workloads', x: columns.ring, shown: model.rows.some(row => row.workload !== null) },
        { title: 'ConfigMaps', x: configX, shown: model.configMaps.length > 0 },
    ] as const;
    return {
        height, boxes,
        orchestrator: { x: columns.door, y: 8, width: width - columns.door - 1, height: height - 16 },
        columns: titles.filter(item => item.shown).map(({ title, x }) => ({ title, x })),
        stems: model.rows.flatMap(({ workload, services }) => (workload === null ? []
            : services.map(({ name }) => {
                const box = boxes[`service:${name}`]!;
                const ring = boxes[`workload:${workload}`]!;
                return {
                    workload,
                    path: new Way(right(box), middle(box)).slope(ring.x, middle(ring)).done.path,
                };
            }))),
        lines: Object.fromEntries(
            model.lines.map(line => [line.id, wayOf(line, ground, places)])),
        older: model.olderJobs ? { x: columns.ring - RING, y: bottom + 16 } : null,
    };
}
