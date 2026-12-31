// What the map shows: the parts of the orchestrator, and the lines between them.
import type { CallerRef, Connections, MadeCalls, RefusedCalls, Workload } from '../../api/types';
import type { Run } from '../../timeline/runs';
import { orderJobs } from '../lines';
import { type Outcomes, outcomesOf } from '../outcomes';

/** `workload:a`, `service:a`, `route:/a`, `config:a`, `client:cli`, `door:gateway`. */
export type NodeId = string;
export type LineState = 'live' | 'called' | 'possible' | 'refused';

/** Calls of the last minutes that ended with an error, and how many there ever were. */
export interface Trouble { kind: 'failed' | 'expected'; count: number }

export interface Line extends Outcomes {
    id: string;
    from: NodeId;
    to: NodeId;
    /** `way`: through a door; `open`: a client to a Service, as it can call them all. */
    kind: 'call' | 'open' | 'way' | 'values';
    state: LineState;
    capabilities: string[];
    /** Those only in the code, while others of the line have been called. */
    untried: string[];
    /** Why an attempt was refused, where there is something to look at. */
    code: number | null;
    /** It gives the line its colour: a failure wins over an expected error. */
    trouble: Trouble | null;
}

export type Look = LineState | Trouble['kind'];

/** What a line looks like: a refusal stays one, and an error wins over the rest. */
export const lookOf = ({ state, trouble }: Line): Look =>
    (state === 'refused' ? state : trouble?.kind ?? state);

/** What a client could call is a lot, and would hide the rest. */
export const isQuiet = ({ kind, state, trouble }: Line) =>
    kind === 'open' && state !== 'live' && trouble === null;

export interface Row {
    workload: string | null;
    services: { name: string; registered: boolean }[];
}

export interface MapModel {
    /** What is declared to be connected: only this is in the columns. */
    rows: Row[];
    /** The rest: the Deployments, the ConfigMaps, then the Jobs, which come and go. */
    alone: NodeId[];
    /** Services that are not registered and in nothing declared: only calls tell of them. */
    asked: string[];
    routes: string[];
    /** Those that a workload on the map takes values from. */
    configMaps: string[];
    clients: { id: NodeId; seen: number | null }[];
    gateway: string | null;
    commands: string;
    lines: Line[];
    olderJobs: number;
}

export interface MapData {
    connections: Connections;
    workloads: Workload[];
    runs: Run[];
    endedSeen: Record<string, number>;
    /** On the clock of the orchestrator. */
    now: number;
    /** The `asked` of the drawings before, in their order. */
    asked?: string[];
}

/** The console reads every second and many agents call every 5: with less it would flicker. */
const LIVE_S = 10;
/** How long an error gives its colour to the line, however many calls go well after it. */
const TROUBLE_S = 5;
/** The caller was stopped while its call waited: nothing to look at. */
const STOPPED = 503;
/** Those that can call a Service, whether they were seen or not. */
const CALLING = ['mcp_server', 'cli'];
const CLIENTS = [...CALLING, 'web_interface'];
const GATEWAY = 'door:gateway';
const COMMANDS = 'door:commands';

export const nodeOf = ({ kind, name }: CallerRef): NodeId => `${kind}:${name}`;

/** The name in a node: it may have colons of its own. */
export const nameOf = (id: NodeId) => id.slice(id.indexOf(':') + 1);

type Told = Pick<Line, 'state' | 'code'>;

/**
 * What the calls of one line and its refusals, one at most, come to. A refusal does not
 * say of which capability: where there are `several`, one served does not close it.
 */
function told(
    calls: MadeCalls[], refusal: RefusedCalls | undefined, several: boolean, now: number,
): Told {
    const looked = refusal && refusal.code !== STOPPED ? refusal : null;
    const isLast = looked && calls.every(call => looked.last > call.last);
    if (calls.some(call => call.running > 0 || now - call.last < LIVE_S)) {
        const isNew = several && looked && now - looked.last < LIVE_S;
        return { state: 'live', code: isLast || isNew ? looked.code : null };
    }
    if (isLast) return { state: 'refused', code: looked.code };
    return { state: calls.length || refusal ? 'called' : 'possible', code: null };
}

const RANK: LineState[] = ['live', 'refused', 'called', 'possible'];
function mostActive(found: Told[]): Told {
    const [first] = [...found].sort((a, b) => RANK.indexOf(a.state) - RANK.indexOf(b.state));
    return { state: first?.state ?? 'possible', code: first?.code ?? null };
}

const sorted = (names: Iterable<string | null>) =>
    [...new Set(names)].filter(name => name !== null).sort();

function troubleOf({ expected, failed }: Outcomes, now: number): Trouble | null {
    if (failed && now - failed.last < TROUBLE_S) return { kind: 'failed', count: failed.count };
    if (expected && now - expected.last < TROUBLE_S) {
        return { kind: 'expected', count: expected.count };
    }
    return null;
}

const NO_ERRORS: Outcomes & Pick<Line, 'trouble'> = { expected: null, failed: null, trouble: null };

// The first `>` is the one between the two: a name may have others.
const idOf = (from: NodeId, to: NodeId) => `${from.replace(/[%>]/g, encodeURIComponent)}>${to}`;

const join = (
    from: NodeId, to: NodeId, kind: Line['kind'], capabilities: Iterable<string | null>, how: Told,
    errors = NO_ERRORS,
): Line => ({
    id: idOf(from, to), from, to, kind, capabilities: sorted(capabilities), untried: [],
    ...how, ...errors,
});

/** What a line may be made of: its code, its calls and its refusals, by their ends. */
class Traffic {
    readonly #calls = new Map<string, MadeCalls[]>();
    readonly #refusals = new Map<string, RefusedCalls>();
    readonly #targets = new Map<NodeId, Set<string>>();

    constructor({ calls, refused }: Connections, private readonly now: number) {
        for (const call of calls) {
            const from = nodeOf(call.from);
            const to = `service:${call.service}`;
            const key = JSON.stringify([from, to]);
            this.#calls.set(key, [...this.#calls.get(key) ?? [], call]);
            this.#reached(from).add(to);
        }
        for (const refusal of refused) {
            const from = nodeOf(refusal.from);
            const to = `service:${refusal.service}`;
            this.#refusals.set(JSON.stringify([from, to]), refusal);
            this.#reached(from).add(to);
        }
    }

    #reached(from: NodeId): Set<string> {
        const found = this.#targets.get(from) ?? new Set();
        this.#targets.set(from, found);
        return found;
    }

    /** What a caller has called, or tried to. */
    targets(from: NodeId): NodeId[] {
        return [...this.#targets.get(from) ?? []];
    }

    line(from: NodeId, to: NodeId, kind: Line['kind'], known: (string | null)[]): Line {
        const key = JSON.stringify([from, to]);
        const calls = this.#calls.get(key) ?? [];
        const made = new Set<string | null>(calls.map(call => call.capability));
        const several = new Set([...known, ...made]).size > 1;
        const outcomes = outcomesOf(calls);
        return {
            ...join(from, to, kind, [...known, ...made],
                told(calls, this.#refusals.get(key), several, this.now),
                { ...outcomes, trouble: troubleOf(outcomes, this.now) }),
            untried: made.size ? sorted(known.filter(name => !made.has(name))) : [],
        };
    }
}

function callsOfWorkloads({ workloads }: Connections, traffic: Traffic): Line[] {
    return workloads.flatMap(({ name, written_calls }) => {
        const from = `workload:${name}`;
        const known = new Map<NodeId, (string | null)[]>();
        for (const { service, capability } of written_calls) {
            if (service === null) continue;
            const to = `service:${service}`;
            known.set(to, [...known.get(to) ?? [], capability]);
        }
        for (const to of traffic.targets(from)) if (!known.has(to)) known.set(to, []);
        return [...known].map(([to, capabilities]) => traffic.line(from, to, 'call', capabilities));
    });
}

function throughTheGateway({ gateway, routes }: Connections, traffic: Traffic, now: number): Line[] {
    const calls = routes.map(({ address, service, capabilities }) =>
        traffic.line(`route:${address}`, `service:${service}`, 'call', capabilities));
    if (!gateway || !routes.length) return calls;
    const all = outcomesOf(calls);
    return [
        join('client:http', GATEWAY, 'way', [], mostActive(calls),
            { ...all, trouble: troubleOf(all, now) }),
        ...calls.map(({ from, state, code, expected, failed, trouble }) =>
            join(GATEWAY, from, 'way', [], { state, code }, { expected, failed, trouble })),
        ...calls,
    ];
}

function throughTheCommands(
    { workloads, services, clients }: Connections, traffic: Traffic, now: number,
): Line[] {
    const seen = new Map(clients.map(({ name, last }) => [name, last]));
    const names = sortedClients(seen.keys());
    const ways = names.map(name => {
        const last = seen.get(name);
        const state = last === undefined ? 'possible' : now - last < LIVE_S ? 'live' : 'called';
        return join(`client:${name}`, COMMANDS, 'way', [], { state, code: null });
    });
    const offered = new Map(workloads.map(item => [item.name, item.capabilities]));
    // Only those registered: a name that was written wrong is not to move the others.
    const open = names.flatMap(name => {
        const from = `client:${name}`;
        const called = new Set(traffic.targets(from));
        return services
            .map(service => ({
                to: `service:${service.name}`, capabilities: offered.get(service.workload) ?? [],
            }))
            .filter(({ to, capabilities }) => called.has(to)
                || (CALLING.includes(name) && capabilities.length > 0))
            .map(({ to, capabilities }) => traffic.line(from, to, 'open', capabilities));
    });
    return [...ways, ...open];
}

const sortedClients = (seen: Iterable<string>) => [...new Set([...CLIENTS, ...seen])];

function valuesTaken({ workloads }: Connections): Line[] {
    return workloads.flatMap(({ name, config_maps }) => sorted(config_maps).map(map =>
        join(`config:${map}`, `workload:${name}`, 'values', [], { state: 'called', code: null })));
}

/**
 * The workloads that take values from a ConfigMap, or have a call in their code: also one
 * to a Service chosen at run time, which has no line before it is made.
 */
const linkedOf = ({ workloads }: Connections) => new Set(workloads
    .filter(({ config_maps, written_calls }) => config_maps.length > 0 || written_calls.length > 0)
    .map(({ name }) => name));

/**
 * Only names and what is declared give the places, so that nothing moves because
 * something was called. A Job goes with the others, below, unless it has a Service.
 */
function rowsOf(connections: Connections, workloads: Workload[], jobs: Workload[]): Row[] {
    const { routes, services } = connections;
    const linked = linkedOf(connections);
    const known = new Set(workloads.map(item => item.name));
    const place = new Map<string, number>();
    routes.forEach(({ service }, i) => { if (!place.has(service)) place.set(service, i); });
    const at = (service: string) => place.get(service) ?? routes.length;
    const served = new Map<string, Row>();
    for (const { name, workload } of services) {
        const there = known.has(workload);
        const key = there ? `workload:${workload}` : `service:${name}`;
        const row = served.get(key) ?? { workload: there ? workload : null, services: [] };
        row.services.push({ name, registered: true });
        served.set(key, row);
    }
    const first = (row: Row) => Math.min(...row.services.map(({ name }) => at(name)));
    const called = (row: Row) => row.workload ?? row.services[0]!.name;
    const rows = [...served.values()];
    for (const row of rows) {
        row.services.sort((a, b) => at(a.name) - at(b.name) || compare(a.name, b.name));
    }
    rows.sort((a, b) => first(a) - first(b) || compare(called(a), called(b)));
    const calling = (items: Workload[]) => items.map(item => item.name)
        .filter(name => linked.has(name) && !served.has(`workload:${name}`));
    return [
        ...rows,
        ...[...calling(deploymentsOf(workloads)), ...calling(jobs)]
            .map(name => ({ workload: name, services: [] })),
    ];
}

const deploymentsOf = (workloads: Workload[]) => workloads
    .filter(item => item.workload_type !== 'job').sort((a, b) => compare(a.name, b.name));

/** The Jobs last, and before them the ConfigMaps of those that are not drawn. */
function aloneOf(
    { workloads: told }: Connections, workloads: Workload[], jobs: Workload[], rows: Row[],
    unused: string[],
): NodeId[] {
    const connected = new Set(rows.map(row => row.workload));
    const left = (items: Workload[]) => items.map(item => item.name)
        .filter(name => !connected.has(name)).map(name => `workload:${name}`);
    const taken = new Set(told.flatMap(item => item.config_maps));
    const maps = [...unused].sort((a, b) => Number(taken.has(a)) - Number(taken.has(b)));
    return [
        ...left(deploymentsOf(workloads)), ...maps.map(name => `config:${name}`), ...left(jobs),
    ];
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * The Services that are asked for and not registered: `written` in what is declared of
 * the parts on the map, and the others in the order in which they were seen, as a new one
 * is to move nothing.
 */
function notRegistered(
    { services, workloads, routes }: Connections, lines: Line[], drawn: Set<string>, before: string[],
): { written: Row[]; asked: string[] } {
    const registered = new Set(services.map(({ name }) => name));
    const missing = sorted(lines.map(line => line.to).filter(id => id.startsWith('service:'))
        .map(nameOf)).filter(name => !registered.has(name));
    const declared = new Set([
        ...routes.map(({ service }) => service),
        ...workloads.filter(({ name }) => drawn.has(name))
            .flatMap(item => item.written_calls).map(call => call.service),
    ]);
    const place = (name: string) => {
        const at = before.indexOf(name);
        return at < 0 ? before.length : at;
    };
    return {
        written: missing.filter(name => declared.has(name))
            .map(name => ({ workload: null, services: [{ name, registered: false }] })),
        asked: missing.filter(name => !declared.has(name)).sort((a, b) => place(a) - place(b)),
    };
}

export function mapModel(
    { connections, workloads, runs, endedSeen, now, asked = [] }: MapData,
): MapModel {
    const { services, gateway, routes } = connections;
    const { shown, older } = orderJobs(
        workloads.filter(item => item.workload_type === 'job'), runs, endedSeen, now);
    const behind = new Set(services.map(item => item.workload));
    const folded = new Set(older.map(item => item.name).filter(name => !behind.has(name)));
    const rows = rowsOf(connections, workloads, shown);
    const drawn = new Set(workloads.map(item => item.name).filter(name => !folded.has(name)));
    const isDrawn = (id: NodeId) => !id.startsWith('workload:') || drawn.has(nameOf(id));

    const traffic = new Traffic(connections, now);
    const lines = [
        ...throughTheGateway(connections, traffic, now),
        ...callsOfWorkloads(connections, traffic),
        ...throughTheCommands(connections, traffic, now),
        ...valuesTaken(connections),
    ].filter(line => isDrawn(line.from) && isDrawn(line.to));

    const missing = notRegistered(connections, lines, drawn, asked);
    const maps = sorted([
        ...connections.config_maps, ...connections.workloads.flatMap(item => item.config_maps),
    ]);
    const used = new Set(lines.filter(line => line.kind === 'values').map(line => nameOf(line.from)));

    const http = [...connections.calls, ...connections.refused]
        .filter(item => item.from.kind === 'route').map(item => item.last);
    const seen = new Map(connections.clients.map(({ name, last }) => [name, last]));
    return {
        rows: [...rows, ...missing.written],
        alone: aloneOf(
            connections, workloads, shown, rows, maps.filter(name => !used.has(name))),
        asked: missing.asked,
        routes: routes.map(({ address }) => address),
        configMaps: maps.filter(name => used.has(name)),
        clients: [
            { id: 'client:http', seen: http.length ? Math.max(...http) : null },
            ...sortedClients(seen.keys())
                .map(name => ({ id: `client:${name}`, seen: seen.get(name) ?? null })),
        ],
        gateway: gateway && `${gateway.host}:${gateway.port}`,
        commands: connections.commands.replace(/^tcp:\/\//, ''),
        lines,
        olderJobs: folded.size,
    };
}
