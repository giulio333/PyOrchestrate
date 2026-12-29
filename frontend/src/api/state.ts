// Read the whole state of the engine, adding to the history already held.
import { ApiError, request } from './client';
import type {
    Agent, AgentStats, Connections, HistoryEvent, ManifestState, ReportedAnswer,
    Workload,
} from './types';

const MAX_EVENTS = 20_000;
// The orchestrator keeps the last two of each agent, apart from the other events.
const HEARTBEAT = 'agent_heartbeat';
const HEARTBEATS_KEPT = 2;
// More than the orchestrator can hold: by default it answers the last 100 only.
export const EVERY_EVENT = 1_000_000;

type Reading<T> = { state: T } | {
    /** Why there is none, as the server says it. */
    refusal: string;
};

export type ManifestReading = {
    /** When it was asked, on `performance.now()`: a change made since is not in it. */
    asked: number;
} & Reading<ManifestState>;

export type ConnectionsReading = Reading<Connections>;

export type ReportedReading = Reading<ReportedAnswer>;

export interface EngineState {
    workloads: Workload[];
    agents: Agent[];
    stats: AgentStats[] | null;
    events: HistoryEvent[];
    instance: string;
    clock: { engine: number; local: number };
    since: number | null;
    /**
     * By workload_id, when a Job first read without a result was read with one, on
     * the engine's clock: all there is to say of an end the history does not hold.
     */
    endedSeen: Record<string, number>;
    /** The worker slots held, of those the orchestrator has. */
    slots: { used: number; total: number };
    /** The statistics were asked and the orchestrator does not allow them. */
    statsRefused: boolean;
    /** null when nobody asked for it. */
    manifest: ManifestReading | null;
    /** The same. */
    connections: ConnectionsReading | null;
    /** What the agents report of their work, the same. */
    reported: ReportedReading | null;
    /** The highest seq read, also once its event has been forgotten. */
    lastSeq: number;
    /** How many calls to the Services the orchestrator keeps, apart from `events`. */
    callsKept: number;
}

/** The event of a call to a Service. */
export const CALL = 'CAPABILITY_INVOKED';

interface Ring { capacity: number; current_size: number; oldest_seq: number }

export interface HistoryAnswer {
    events: (Omit<HistoryEvent, 'data'> & { data: Record<string, string> | null })[];
    instance: string;
    now: number;
    capacity_info: {
        stores: { __default__: Ring; [CALL]: Ring };
    };
}

interface AgentsAnswer {
    agents: Agent[];
    max_workers: number;
}

type RawStats = Record<keyof AgentStats, unknown>;
const MEASURES = ['uptime', 'cpu_percent', 'memory_mb', 'memory_percent', 'threads'] as const;

function measured(raw: RawStats): AgentStats {
    const found = { ...raw };
    for (const key of MEASURES) if (found[key] === 'N/A') found[key] = null;
    return found as AgentStats;
}

// Only what the console uses: thousands of them stay in memory.
export function toEvent(raw: HistoryAnswer['events'][number]): HistoryEvent {
    const { seq, t_wall, event_name, agent, severity, category, data } = raw;
    return { seq, t_wall, event_name, agent, severity, category, data: data ?? {} };
}

/**
 * Drop the heartbeats that newer ones replace, as the orchestrator does. Nothing
 * goes for its age: how far back a page looks is its own matter.
 */
function withoutOldBeats(events: HistoryEvent[]): HistoryEvent[] {
    const beats = new Map<string | null, number>();
    const kept: HistoryEvent[] = [];
    for (let i = events.length - 1; i >= 0; i -= 1) {
        const event = events[i]!;
        if (event.event_name === HEARTBEAT) {
            const seen = beats.get(event.agent) ?? 0;
            if (seen === HEARTBEATS_KEPT) continue;
            beats.set(event.agent, seen + 1);
        }
        kept.push(event);
    }
    return kept.reverse();
}

type Remembered = Pick<EngineState, 'events' | 'since' | 'lastSeq'>;

/** Join the answer to what was held; `events` stays the same array if it can. */
function remember(previous: EngineState | null, answer: HistoryAnswer): Remembered {
    const store = answer.capacity_info.stores.__default__;
    const full = store.current_size >= store.capacity;
    const lastSeq = previous?.lastSeq ?? 0;
    // Events were dropped unread: a run whose end is lost would live for ever.
    const gap = full && store.oldest_seq > lastSeq + 1;
    const base = gap ? null : previous;
    const incoming = answer.events.map(toEvent);
    const held = base?.events ?? [];
    const all = incoming.length ? [...held, ...incoming] : held;
    const kept = withoutOldBeats(all);
    let events = kept.length === all.length ? all : kept;
    let since = base ? base.since : null;
    if (!base && full && store.oldest_seq > 1) {
        since = incoming.find(event => event.event_name !== HEARTBEAT)?.t_wall ?? null;
    }
    if (events.length > MAX_EVENTS) {
        events = events.slice(-MAX_EVENTS);
        since = events[0]!.t_wall;
    }
    return { events, since, lastSeq: incoming.at(-1)?.seq ?? lastSeq };
}

function historyPath(previous: EngineState | null): string {
    const after = previous?.lastSeq;
    // The calls are many, and would come first and last on every page.
    const path = `/api/history?last=${EVERY_EVENT}&calls=false`;
    return after ? `${path}&after_seq=${after}` : path;
}

function endsSeen(
    previous: EngineState | null, workloads: Workload[], now: number,
): Record<string, number> {
    const results = new Map(workloads.map(item => [item.workload_id, item.result]));
    const seen = { ...previous?.endedSeen };
    for (const { workload_id, result } of previous?.workloads ?? []) {
        // A Deployment has no result, and so none that is new.
        if (result === null && results.get(workload_id)) seen[workload_id] = now;
    }
    return seen;
}

/** A starting or stopping replica holds its slot as one that runs does. */
const heldSlots = (workloads: Workload[]) => workloads.reduce(
    (sum, { starting, active, stopping }) => sum + starting + active + stopping, 0);

/** null when the orchestrator does not allow them: the rest can still be shown. */
async function readStats(signal?: AbortSignal): Promise<AgentStats[] | null> {
    try {
        const answer = await request<{ agents: RawStats[] }>(
            '/api/orchestrator/stats', undefined, signal);
        return answer.agents.map(measured);
    } catch (error) {
        if (error instanceof ApiError && error.kind === 'refused') return null;
        throw error;
    }
}

/** A refusal is an answer too, for instance without the `manifest` extra. */
async function readOrRefusal<T>(path: string, signal?: AbortSignal): Promise<Reading<T>> {
    try {
        return { state: await request<T>(path, undefined, signal) };
    } catch (error) {
        const answered = error instanceof ApiError
            && (error.kind === 'refused' || error.kind === 'failed');
        if (!answered) throw error;
        return { refusal: error.message };
    }
}

async function readManifest(signal?: AbortSignal): Promise<ManifestReading> {
    const asked = performance.now();
    return { asked, ...await readOrRefusal<ManifestState>('/api/manifest', signal) };
}

/** null when another orchestrator has just taken the place of this one. */
async function readConnections(
    instance: string, signal?: AbortSignal,
): Promise<ConnectionsReading | null> {
    const found = await readOrRefusal<Connections>('/api/connections', signal);
    return 'state' in found && found.state.instance !== instance ? null : found;
}

export async function readState(
    previous: EngineState | null,
    options: {
        stats: boolean; manifest?: boolean; connections?: boolean; reported?: boolean;
    },
    signal?: AbortSignal,
): Promise<EngineState> {
    const get = <T>(path: string) => request<T>(path, undefined, signal);
    const { workloads } = await get<{ workloads: Workload[] }>('/api/workloads');
    // Agents before history: the registration of an agent seen in the first
    // is then among the events of the second.
    const { agents, max_workers } = await get<AgentsAnswer>('/api/agents');
    const slots = { used: heldSlots(workloads), total: max_workers };
    const answer = await get<HistoryAnswer>(historyPath(previous));
    const clock = { engine: answer.now, local: performance.now() };
    // Another orchestrator: nothing read so far can be trusted to be about it.
    if (previous && answer.instance !== previous.instance) {
        return readState(null, options, signal);
    }
    const stats = options.stats ? await readStats(signal) : null;
    const statsRefused = options.stats && stats === null;
    const manifest = options.manifest ? await readManifest(signal) : null;
    const { instance } = answer;
    const connections = options.connections ? await readConnections(instance, signal) : null;
    const reported = options.reported
        ? await readOrRefusal<ReportedAnswer>('/api/reported-state', signal) : null;
    const endedSeen = endsSeen(previous, workloads, clock.engine);
    return {
        workloads, agents, slots, stats, statsRefused, manifest, connections,
        reported, instance, clock, endedSeen,
        callsKept: answer.capacity_info.stores[CALL].current_size,
        ...remember(previous, answer),
    };
}

/** The time on the engine's clock, in seconds, at `local` of `performance.now()`. */
export function engineNow(state: Pick<EngineState, 'clock'>, local = performance.now()): number {
    return state.clock.engine + (local - state.clock.local) / 1000;
}
