// A fetch that answers as pyorchestrate-web did when the fixtures were recorded.
import { vi } from 'vitest';
import agentClasses from './fixtures/agent-classes.json';
import agents from './fixtures/agents.json';
import consoleInfo from './fixtures/console.json';
import recorded from './fixtures/history.json';
import stats from './fixtures/stats.json';
import status from './fixtures/status.json';
import workloads from './fixtures/workloads.json';

export interface Reply {
    status: number;
    body: unknown;
}

export type Answer = Reply | 'down' | 'hang';

export interface Call {
    path: string;
    init: RequestInit;
}

export type RawEvent = Omit<(typeof recorded.body.data.events)[number], 'agent' | 'data'> & {
    agent: string | null;
    data: object | null;
};

type Recorded = typeof recorded.body.data;
type Store = Recorded['capacity_info']['stores']['__default__'];

export const NOW = recorded.body.data.now;
export const INSTANCE = recorded.body.data.instance;
export const EVENTS: RawEvent[] = recorded.body.data.events;

/** A recorded event with another number, and whatever else differs. */
export function event(seq: number, changes: Partial<RawEvent> = {}): RawEvent {
    return { ...EVENTS[0]!, seq, t_wall: NOW - 1, ...changes };
}

export function events(from: number, to: number): RawEvent[] {
    return Array.from({ length: to - from + 1 }, (_, i) => event(from + i));
}

export function history(
    found: RawEvent[] = EVENTS,
    changes: { now?: number; instance?: string; store?: Partial<Store> } = {},
): Reply {
    const { store, ...data } = changes;
    const kept: Store = {
        capacity: 5000,
        current_size: found.length,
        oldest_seq: found[0]?.seq ?? 0,
        newest_seq: found.at(-1)?.seq ?? 0,
        ...store,
    };
    const capacity_info = { stores: { __default__: kept } };
    const body = {
        ...recorded.body,
        data: { ...recorded.body.data, events: found, capacity_info, ...data },
    };
    return { status: 200, body };
}

export interface Fake {
    calls: Call[];
    /** The paths asked so far, without their queries. */
    paths: () => string[];
    history: Answer[];
    /** Replaces the usual answer of every path. */
    every: Answer | null;
    post: Answer;
    manifest: Answer;
}

const USUAL: Record<string, Reply> = {
    '/api/workloads': workloads,
    '/api/agents': agents,
    '/api/agent-classes': agentClasses,
    '/api/console': consoleInfo,
    '/api/orchestrator/stats': stats,
    '/api/orchestrator/status': status,
};

function reply({ status, body }: Reply): Response {
    const text = typeof body === 'string' ? body : JSON.stringify(body);
    return new Response(text, { status });
}

/** Stand in for fetch. Queued history answers go first, the last one stays. */
export function fakeFetch(): Fake {
    const fake: Fake = {
        calls: [],
        paths: () => fake.calls.map(call => call.path.split('?')[0]!),
        history: [history()],
        every: null,
        post: { status: 200, body: { status: 'success', data: {} } },
        manifest: { status: 200, body: { instance: INSTANCE, generation: 1, yaml: 'version: 1' } },
    };
    const next = (path: string, method?: string): Answer => {
        if (fake.every) return fake.every;
        if (method === 'POST') return fake.post;
        if (path.startsWith('/api/history')) {
            return fake.history.length > 1 ? fake.history.shift()! : fake.history[0]!;
        }
        if (path === '/api/manifest') return fake.manifest;
        return USUAL[path] ?? { status: 404, body: { detail: 'Not Found' } };
    };
    vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
        init.signal?.throwIfAborted();
        fake.calls.push({ path, init });
        const answer = next(path, init.method);
        if (answer === 'down') throw new TypeError('fetch failed');
        if (answer !== 'hang') return reply(answer);
        return new Promise<Response>((_, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason));
        });
    });
    return fake;
}
