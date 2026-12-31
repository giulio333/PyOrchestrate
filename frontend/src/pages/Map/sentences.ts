// The map in words: what is under the title, and what is said of each part.
import type { Connections, WrittenCall } from '../../api/types';
import { duration } from '../../ui/format';
import { listed } from '../Agents/words';
import { outcomesOf } from '../outcomes';
import { type Line, type MapModel, nameOf, type NodeId } from './model';

export interface Sentence { title: string; more: string }

const NOTHING_POINTED: Sentence = {
    title: 'Everything the orchestrator runs, and how it is connected.',
    more: 'Point at anything to follow its connections.',
};

/** `a`, `a and b`, `a, b and c`, `a, b and 3 more`. */
const few = (items: string[]) =>
    listed(items.length > 3 ? [...items.slice(0, 2), `${items.length - 2} more`] : items);

const joined = (parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ');

/** In one unit, as the console reads it again every second. */
export function ago(seen: number | null, now: number): string {
    if (seen === null) return 'Not seen yet';
    if (now - seen < 10) return 'Now';
    return `${duration(now - seen).split(' ').slice(0, 2).join(' ')} ago`;
}

function lastSeen(seen: number | null, now: number): string {
    const words = ago(seen, now);
    if (seen === null) return `${words}.`;
    return words === 'Now' ? 'Last seen just now.' : `Last seen ${words}.`;
}

const REASONS: Record<number, string> = {
    400: 'The arguments do not fit.',
    403: 'It has side effects, and the caller did not allow them.',
    404: 'It had no such capability, or was not registered yet.',
    409: 'No replica is ready.',
    429: 'Every replica is busy.',
    504: 'No replica was free in time.',
};

/** What is asked again and again while the sentences are made. */
class Known {
    readonly #registered: Set<string>;
    constructor(readonly model: MapModel, readonly connections: Connections, readonly now: number) {
        this.#registered = new Set(connections.services.map(item => item.name));
    }

    isRegistered = (service: string) => this.#registered.has(service);

    reason = ({ code, from, to }: Line): string => {
        if (code === 404 && !this.isRegistered(nameOf(to))) {
            return 'There is no Service with this name.';
        }
        // Behind a busy Service the calls of an agent wait, as many as it may have.
        if (code === 429 && !from.startsWith('route:')) {
            return 'Too many calls of this agent were waiting already.';
        }
        return REASONS[code!] ?? '';
    };

    reasons = (lines: Line[]) => [...new Set(lines.map(this.reason))].filter(Boolean).join(' ');

    calls = (end: 'from' | 'to', node: NodeId) =>
        this.model.lines.filter(line => line.kind === 'call' && line[end] === node);

    /** Also the clients that tried: that all of them could goes without saying. */
    callers = (service: NodeId) => this.model.lines.filter(line => line.to === service
        && (line.kind === 'call' || (line.kind === 'open' && line.state !== 'possible')));
}

const has = (...states: Line['state'][]) => (line: Line) => states.includes(line.state);

/** The text of an error, as the end of a sentence: it may have none. */
const quoted = (message: string) => {
    const text = message.trim();
    return `${text && `: ${text}`}${/[.!?…]$/.test(text) ? '' : '.'}`;
};

/**
 * How the calls of some lines ended, where any ended with an error. `where` tells the
 * other end of a line: `to store`, `of collector`.
 */
function endedBadly(lines: Line[], where: (line: Line) => string): string {
    const { failed, expected } = outcomesOf(lines);
    const last = (kind: 'failed' | 'expected', at: number) =>
        where(lines.find(line => line[kind]?.last === at)!);
    const failures = failed && (failed.count === 1
        ? `A call ${last('failed', failed.last)} failed`
        : `${failed.count} calls failed, the last ${last('failed', failed.last)}`);
    const errors = expected && (expected.count === 1
        ? `A call ${last('expected', expected.last)} ended with an expected error`
        : `${expected.count} calls ended with expected errors, the last ${last('expected', expected.last)}`);
    return joined([
        failures && failures + quoted(failed.message),
        errors && `${errors}, ${expected.reason}${quoted(expected.message)}`,
    ]);
}

const toService = ({ to }: Line) => `to ${nameOf(to)}`;

const CLIENTS: Record<string, string> = {
    mcp_server: 'an AI assistant', cli: 'the CLI', web_interface: 'this console',
};

/** Who calls, inside a sentence. */
const callerOf = ({ from }: Line) => (from.startsWith('client:')
    ? CLIENTS[nameOf(from)] ?? 'another client' : nameOf(from));

interface Called { to: NodeId; capabilities: string[] }

/** `latest of sensors and save of store`; only the Service where nothing else is known. */
const whatIsCalled = (lines: Called[]) => few(lines.map(({ to, capabilities }) => (
    capabilities.length ? `${few(capabilities)} of ${nameOf(to)}` : nameOf(to))));

/** The lines as they were called, and what is left of them that never was. */
function triedAndNot(lines: Line[]): { made: Called[]; possible: Called[] } {
    const made = lines.filter(has('live', 'called')).map(({ to, capabilities, untried }) =>
        ({ to, capabilities: capabilities.filter(name => !untried.includes(name)) }));
    const possible = lines.flatMap(line => (line.state === 'possible' ? [line]
        : line.untried.length && line.state !== 'refused'
            ? [{ to: line.to, capabilities: line.untried }] : []));
    return { made, possible };
}

/** `collector.py, lines 42 and 48`. */
function places(calls: WrittenCall[]): string {
    const files = new Map<string, Set<number>>();
    for (const { file, line } of calls) {
        const lines = files.get(file) ?? new Set();
        if (line !== null) lines.add(line);
        files.set(file, lines);
    }
    return [...files].map(([file, found]) => {
        const lines = [...found].sort((a, b) => a - b).map(String);
        if (!lines.length) return file;
        return `${file}, ${lines.length === 1 ? 'line' : 'lines'} ${few(lines)}`;
    }).join(', and ');
}

const ofCaller = (line: Line) => `of ${callerOf(line)}`;

/** What the workload does by itself: null if it calls nothing. */
function calling(name: string, known: Known, atRunTime: boolean): Sentence | null {
    const lines = known.calls('from', `workload:${name}`);
    const refused = lines.filter(has('refused'));
    const { made, possible } = triedAndNot(lines);
    // Of a line that is green for its other calls.
    const some = lines.filter(line => line.code !== null && line.state !== 'refused');
    const also = some.length > 0
        && `A call to ${few(some.map(line => nameOf(line.to)))} was refused. ${known.reasons(some)}`;
    const bad = endedBadly(lines, toService);
    const could = possible.length > 0 && `It can also call ${whatIsCalled(possible)}.`;
    if (refused.length) {
        return {
            title: `${name} could not reach ${few(refused.map(line => nameOf(line.to)))}.`,
            more: joined([
                known.reasons(refused), bad, made.length > 0 && `It calls ${whatIsCalled(made)}.`,
                also, could,
            ]),
        };
    }
    if (made.length) {
        return { title: `${name} calls ${whatIsCalled(made)}.`, more: joined([bad, also, could]) };
    }
    if (possible.length) {
        return {
            title: `${name} can call ${whatIsCalled(possible)}, and has not tried yet.`, more: '',
        };
    }
    return atRunTime
        ? { title: `${name} calls a Service chosen at run time.`, more: '' } : null;
}

function aWorkload(name: string, known: Known): Sentence {
    const found = known.connections.workloads.find(item => item.name === name);
    // The two are read one after the other: the next reading has it.
    if (!found) return { title: `${name} has just been added.`, more: '' };
    const services = known.connections.services
        .filter(item => item.workload === name).map(item => item.name);
    const maps = [...found.config_maps].sort();
    const written = found.written_calls.filter(call => call.service !== null);
    const atRunTime = found.written_calls.filter(call => call.service === null);
    const calls = calling(name, known, atRunTime.length > 0);
    // One that is called without being in the code may be the one chosen at run time.
    const inCode = new Set(written.map(call => `service:${call.service}`));
    const isSeen = known.calls('from', `workload:${name}`).some(line => !inCode.has(line.to));
    const received = endedBadly(
        services.flatMap(service => known.callers(`service:${service}`)), ofCaller);
    const values = maps.length > 0 && `Takes values from ${few(maps)}.`;
    if (calls) {
        return {
            title: calls.title,
            more: joined([
                calls.more, written.length > 0 && `Written in ${places(written)}.`,
                atRunTime.length > 0 && (calls.title.endsWith('run time.')
                    ? `Written in ${places(atRunTime)}.`
                    : `It ${isSeen ? '' : 'also '}calls a Service chosen at run time, in ${places(atRunTime)}.`),
                services.length > 0 && `Reached as ${few(services)}.`, received, values,
            ]),
        };
    }
    if (services.length) {
        return { title: `${name} is reached as ${few(services)}.`, more: joined([received, values]) };
    }
    if (found.capabilities.length) {
        return {
            title: `${name} has no Service.`,
            more: joined([
                'Nobody can call its capabilities.', values]),
        };
    }
    if (maps.length) return { title: `${name} takes values from ${few(maps)}.`, more: '' };
    return { title: `${name} is connected to nothing.`, more: '' };
}

/** The Jobs that have the Service in their code and are told of as `12 more jobs`. */
function notDrawn(service: string, { model, connections }: Known): string[] {
    const drawn = new Set([
        ...model.rows.map(row => `workload:${row.workload}`), ...model.alone,
    ]);
    return connections.workloads
        .filter(({ name, type, written_calls }) => type === 'job' && !drawn.has(`workload:${name}`)
            && written_calls.some(call => call.service === service))
        .map(({ name }) => name);
}

function aService(name: string, known: Known): Sentence {
    const lines = known.callers(`service:${name}`);
    // The agents first: a Route is told by the way in, and a client by its door.
    const callers = (found: Line[]) => {
        const place = ({ from }: Line) => ['workload', 'route', 'client']
            .indexOf(from.slice(0, from.indexOf(':')));
        return few([...found].sort((a, b) => place(a) - place(b)).map(callerOf));
    };
    /** At the start of a sentence: only the words for a client change. */
    const Callers = (found: Line[]) => callers(found).replace(/^(an AI|the CLI|this console|another client)\b/,
        words => words[0]!.toUpperCase() + words.slice(1));
    if (!known.isRegistered(name)) {
        const more = joined([
            endedBadly(lines, ofCaller),
            lines.length > 0 && `${callers(lines)} call${lines.length === 1 ? 's' : ''} it.`,
        ]);
        return { title: `${name} is not registered.`, more };
    }
    const [refused, made, possible] = [
        lines.filter(has('refused')), lines.filter(has('live', 'called')),
        lines.filter(has('possible')),
    ];
    const some = made.filter(line => line.code !== null);
    const hidden = notDrawn(name, known);
    const more = joined([
        refused.length > 0 && `${Callers(refused)} could not reach it. ${known.reasons(refused)}`,
        endedBadly(lines, ofCaller),
        made.length > 0 && `Called by ${callers(made)}.`,
        some.length > 0 && `A call of ${callers(some)} was refused. ${known.reasons(some)}`,
        possible.length > 0 && `${callers(possible)} can call it.`,
        hidden.length > 0 && `${few(hidden)}, not drawn here, can call it.`,
    ]);
    const { workload } = known.connections.services.find(item => item.name === name)!;
    if (!known.model.rows.some(row => row.workload === workload)) {
        return { title: `${name} leads to ${workload}, which is not there.`, more };
    }
    return { title: `${name} is the way into ${workload}.`, more: more || 'Nothing calls it.' };
}

function aRoute(address: string, known: Known): Sentence {
    const { service, capabilities } =
        known.connections.routes.find(item => item.address === address)!;
    const calls = known.calls('from', `route:${address}`);
    const refused = calls.filter(line => line.code !== null);
    return {
        title: `${address} reaches the Service ${service}.`,
        more: joined([
            capabilities.length > 0 && `It opens ${few(capabilities)}.`,
            refused.length > 0 && `${refused.some(has('refused')) ? 'The last' : 'A'} call was refused. `
                + known.reasons(refused),
            endedBadly(calls, toService),
        ]),
    };
}

/** Of all that comes in through the gateway. */
const throughRoutes = ({ model }: Known) =>
    endedBadly(model.lines.filter(line => line.from.startsWith('route:')), toService);

function aConfigMap(name: string, { connections }: Known): Sentence {
    const users = connections.workloads
        .filter(item => item.config_maps.includes(name)).map(item => item.name);
    if (!users.length) return { title: `No workload takes values from ${name}.`, more: '' };
    return {
        title: `${name} gives values to ${few(users)}.`,
        more: `Changing it does not restart ${users.length === 1 ? 'it' : 'them'}.`,
    };
}

function theGateway(known: Known): Sentence {
    const { gateway, routes } = known.connections;
    if (!gateway) {
        return {
            title: 'The gateway is off.', more: 'With it, HTTP clients could reach the Services.',
        };
    }
    const on = `on port ${gateway.port}`;
    if (!routes.length) {
        return { title: `The gateway answers ${on}, and has no Route to open.`, more: '' };
    }
    const many = `${routes.length} Route${routes.length === 1 ? '' : 's'}`;
    return { title: `The gateway opens ${many} ${on}.`, more: throughRoutes(known) };
}

function aClient(id: NodeId, known: Known): Sentence {
    const { model, now } = known;
    const bad = id === 'client:http' ? throughRoutes(known) : endedBadly(
        model.lines.filter(line => line.kind === 'open' && line.from === id), toService);
    const seen = joined([lastSeen(model.clients.find(item => item.id === id)!.seen, now), bad]);
    switch (id) {
        case 'client:http':
            return model.gateway === null ? {
                title: 'HTTP clients cannot come in, as the gateway is off.', more: '',
            } : {
                title: 'HTTP clients come in through the gateway.',
                more: `They reach only what a Route opens. ${seen}`,
            };
        case 'client:mcp_server':
            return {
                title: 'An AI assistant calls the Services.',
                more: `It goes through the command interface. ${seen}`,
            };
        case 'client:cli':
            return {
                title: 'The CLI talks to the command interface.',
                more: `It can also call the Services. ${seen}`,
            };
        case 'client:web_interface':
            return {
                title: 'This console is a client too.',
                more: joined([
                    'It reads the orchestrator, and can call the Services, through the command interface.',
                    bad,
                ]),
            };
        default:
            return {
                title: 'Another client talks to the command interface.',
                more: `It gives a name that is not known here. ${seen}`,
            };
    }
}

/** Whether the map still has the part: it may go while it is pointed at. */
function isThere(
    node: NodeId, { rows, alone, asked, routes, configMaps, clients }: MapModel,
): boolean {
    const name = nameOf(node);
    if (node.startsWith('door:') || alone.includes(node)) return true;
    if (node.startsWith('client:')) return clients.some(({ id }) => id === node);
    if (node.startsWith('route:')) return routes.includes(name);
    if (node.startsWith('config:')) return configMaps.includes(name);
    if (node.startsWith('workload:')) return rows.some(row => row.workload === name);
    return asked.includes(name)
        || rows.some(row => row.services.some(service => service.name === name));
}

export function sentence(
    node: NodeId | null, model: MapModel, connections: Connections, now: number,
): Sentence {
    if (node === null || !isThere(node, model)) return NOTHING_POINTED;
    const known = new Known(model, connections, now);
    const name = nameOf(node);
    if (node === 'door:gateway') return theGateway(known);
    if (node === 'door:commands') {
        return {
            title: `The command interface answers at ${model.commands}.`,
            more: 'The CLI, this console and the MCP server come in from here.',
        };
    }
    if (node.startsWith('client:')) return aClient(node, known);
    if (node.startsWith('route:')) return aRoute(name, known);
    if (node.startsWith('config:')) return aConfigMap(name, known);
    return node.startsWith('service:') ? aService(name, known) : aWorkload(name, known);
}

/** `4 deployments, 2 jobs, 3 services`. */
export function counted({ workloads, services }: Connections): string {
    const jobs = workloads.filter(item => item.type === 'job').length;
    const counts = [
        [workloads.length - jobs, 'deployment'], [jobs, 'job'], [services.length, 'service'],
    ] as const;
    return counts.filter(([count]) => count > 0)
        .map(([count, word]) => `${count} ${word}${count === 1 ? '' : 's'}`)
        .join(', ') || 'Nothing here yet';
}

/** What to look at: a refused call, a failed one, or a Service that the code calls and is not there. */
export function mapNote({ lines, rows, asked: unknown }: MapModel): { note?: string; tone?: 'bad' } {
    const calls = lines.filter(line => line.kind === 'call');
    const tell = (found: Line[], words: (line: Line) => string) => {
        const others = found.length > 1 ? `, and ${found.length - 1} more like it` : '';
        return { note: `${words(found[0]!)}${others}`, tone: 'bad' as const };
    };
    const refused = calls.filter(has('refused'));
    if (refused.length) {
        return tell(refused, ({ from, to }) => `${nameOf(from)} could not reach ${nameOf(to)}`);
    }
    const some = calls.filter(line => line.code !== null);
    if (some.length) {
        return tell(some, ({ from, to }) => `A call of ${nameOf(from)} to ${nameOf(to)} was refused`);
    }
    const failed = calls.filter(line => line.trouble?.kind === 'failed');
    if (failed.length) {
        return tell(failed, ({ from, to, trouble }) => {
            const { count } = trouble!;
            return `${count === 1 ? 'A call' : `${count} calls`} of ${nameOf(from)} to ${nameOf(to)} failed`;
        });
    }
    const missing = new Set([
        ...rows.flatMap(row => row.services)
            .filter(service => !service.registered).map(({ name }) => name),
        ...unknown,
    ]);
    const asked = calls.filter(line => missing.has(nameOf(line.to)));
    if (!asked.length) return {};
    return tell(asked, ({ from, to }) =>
        `${nameOf(from)} calls ${nameOf(to)}, which is not registered`);
}
