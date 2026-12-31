// What is written on each part of the map, and where it leads.
import type { Connections, Workload } from '../../api/types';
import type { Run } from '../../timeline/runs';
import type { Failure } from '../headline';
import { deploymentRow, type JobLine, jobRow } from '../lines';
import { workloadHref } from '../search';
import { type Box, DOORS, type Layout } from './layout';
import { type MapModel, nameOf, type NodeId } from './model';
import { ago } from './sentences';

export interface Part {
    id: NodeId;
    kind: 'client' | 'door' | 'route' | 'service' | 'workload' | 'config';
    name: string;
    /** Under the name, or beside a Service that leads nowhere. */
    more: string;
    /** What is under the name is a failure. */
    bad?: boolean;
    /** What it is and its name, for who does not see it. */
    called: string;
    /** null for what has no page of its own. */
    href: string | null;
    /** Of a workload: the names of its capabilities. */
    offers?: string[];
    /** It is not there: turned off, never seen, not registered. */
    off: boolean;
    box: Box;
    mark?: { desired: number; ready: number } | JobLine['mark'];
    /** Of a Job that tells it: from 0 to 100. */
    progress?: number;
}

export interface Told {
    connections: Connections;
    workloads: Workload[];
    runs: Run[];
    /** Those that are open. */
    failures: Failure[];
    now: number;
}

const CLIENTS: Record<string, string> = {
    'client:http': 'HTTP clients', 'client:mcp_server': 'AI assistant', 'client:cli': 'CLI',
    'client:web_interface': 'This console', 'client:other': 'Other client',
};

type Placed = Omit<Part, 'box'>;

function clientsOf({ clients }: MapModel, now: number): Placed[] {
    return clients.map(({ id, seen }) => {
        const name = CLIENTS[id] ?? nameOf(id);
        const when = ago(seen, now);
        const more = id === 'client:mcp_server' && seen !== null ? `MCP, ${when.toLowerCase()}` : when;
        return { id, kind: 'client', name, more, called: name, href: null, off: seen === null };
    });
}

/** `:5555`; an address without a port as it is. */
const portOf = (address: string) => /:\d+$/.exec(address)?.[0] ?? address;

const doorsOf = ({ gateway, commands }: MapModel): Placed[] => [
    {
        id: 'door:gateway', kind: 'door', name: DOORS.gateway, called: DOORS.gateway,
        more: gateway === null ? 'Off' : portOf(gateway), href: '/manifest', off: gateway === null,
    },
    {
        id: 'door:commands', kind: 'door', name: DOORS.commands, called: DOORS.commands,
        more: portOf(commands), href: '/agents', off: false,
    },
];

const servicesOf = ({ rows }: MapModel): Placed[] => rows.flatMap(({ workload, services }) =>
    services.map(({ name, registered }) => ({
        id: `service:${name}`, kind: 'service' as const, name, called: `Service ${name}`,
        more: !registered ? 'Not registered' : workload === null ? 'No workload' : '',
        href: '/manifest', off: !registered,
    })));

export function workloadPart(name: string, { connections, workloads, runs, failures, now }: Told): Placed {
    const workload = workloads.find(item => item.name === name)!;
    const id = `workload:${name}`;
    const connected = connections.workloads.find(item => item.name === name);
    const offers = connected?.capabilities ?? [];
    const common = {
        id, kind: 'workload' as const, name, href: workloadHref(name), off: false, offers,
    };
    if (workload.workload_type === 'job') {
        const { mark, state, progress } = jobRow(workload, runs, now);
        const told = progress === undefined ? state.toLowerCase() : `${progress}%`;
        return { ...common, mark, progress, called: `Job ${name}`, more: `Job, ${told}` };
    }
    const { desired, ready, chip } = deploymentRow(workload);
    const bad = failures.some(failure => failure.name === name && failure.failing);
    const agent = bad ? 'Failing' : connected?.classes[0];
    return {
        ...common, mark: { desired, ready }, bad, called: `Deployment ${name}`,
        more: agent ? `${chip} ${agent}` : chip,
    };
}

/** From left to right and from top to bottom, as the keyboard goes through them. */
export function partsOf(model: MapModel, { boxes }: Layout, told: Told): Part[] {
    const inOrder = (parts: Placed[]) => parts
        .map(part => ({ ...part, box: boxes[part.id]! }))
        .sort((a, b) => a.box.y - b.box.y);
    const manifest = { href: '/manifest', more: '', off: false };
    return [
        clientsOf(model, told.connections.now), doorsOf(model),
        model.routes.map(name => ({
            id: `route:${name}`, kind: 'route' as const, name, called: `Route ${name}`, ...manifest,
        })),
        servicesOf(model),
        model.rows.flatMap(({ workload }) => (workload === null ? [] : [workloadPart(workload, told)])),
        model.configMaps.map(name => ({
            id: `config:${name}`, kind: 'config' as const, name, called: `ConfigMap ${name}`,
            ...manifest,
        })),
    ].flatMap(inOrder);
}
