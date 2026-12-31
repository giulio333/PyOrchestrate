import { afterEach, beforeEach, expect, expectTypeOf, test, vi } from 'vitest';
import { openFailures } from '../pages/headline';
import { jobRow } from '../pages/lines';
import { runName } from '../timeline/runName';
import { arrange, buildRuns, visible } from '../timeline/runs';
import { duration, time } from '../ui/format';
import { event, type Fake, fakeFetch, events, EVENTS, history, INSTANCE, NOW } from './fake';
import connections from './fixtures/connections.json';
import reported from './fixtures/reported-state.json';
import recordedNext from './fixtures/history-next.json';
import workloads from './fixtures/workloads.json';
import { type EngineState, engineNow, readState } from './state';

let fake: Fake;

beforeEach(() => { fake = fakeFetch(); });
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

const read = (previous: Parameters<typeof readState>[0] = null) =>
    readState(previous, { stats: false });
const asked = () => fake.calls.filter(call => call.path.startsWith('/api/history'))
    .map(call => new URL(call.path, 'http://x').searchParams);
const seqs = (state: { events: { seq: number }[] }) => state.events.map(item => item.seq);
const last = EVENTS.at(-1)!.seq;

test('reads workloads, agents, then history', async () => {
    const state = await read();
    expect(fake.paths()).toEqual(['/api/workloads', '/api/agents', '/api/history']);
    expect(state.workloads).toEqual(workloads.body.data.workloads);
    expect(state.agents).toHaveLength(4);
    expect(state.stats).toBeNull();
    expect(state.slots).toEqual({ used: 4, total: 12 });
    expect(state.instance).toBe(INSTANCE);
});

test('reads the events without the calls, and how many calls there are', async () => {
    const reply = history();
    const { data } = reply.body as { data: { capacity_info: { stores: object } } };
    Object.assign(data.capacity_info.stores,
        { CAPABILITY_INVOKED: { capacity: 5000, current_size: 12, oldest_seq: 3 } });
    fake.history = [reply];
    expect((await read()).callsKept).toBe(12);
    expect(asked()[0]!.get('calls')).toBe('false');
});

test('counts as in use the slots of replicas that start, run or stop', async () => {
    const answer = fetch;
    const held = [
        { starting: 2, active: 3, stopping: 1, queued: 5 },
        { starting: 0, active: 1, stopping: 0, queued: 0 },
    ];
    vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => (
        path === '/api/workloads'
            ? Response.json({ status: 'success', data: { workloads: held } })
            : answer(path, init)));
    expect((await read()).slots).toEqual({ used: 7, total: 12 });
});

test('reads the statistics when asked, N/A as null', async () => {
    const state = await readState(null, { stats: true });
    expect(fake.paths().at(-1)).toBe('/api/orchestrator/stats');
    expect(state.stats?.[0]).toMatchObject({ uptime: '2s', threads: 2 });
    expect(state.stats?.find(item => item.name === 'publisher')).toMatchObject({
        pid: null, uptime: null, cpu_percent: null,
        memory_mb: null, memory_percent: null, threads: null,
    });
});

test('reads the rest when the statistics are not allowed', async () => {
    const answer = fetch;
    vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => (
        path === '/api/orchestrator/stats'
            ? Response.json({ status: 'error', code: 403, error: 'not allowed' })
            : answer(path, init)));
    const state = await readState(null, { stats: true });
    expect(state.stats).toBeNull();
    expect(state.statsRefused).toBe(true);
    expect(state.agents).toHaveLength(4);
});

test('reads the manifest last, and only when asked', async () => {
    expect((await read()).manifest).toBeNull();
    fake.calls.length = 0;
    const before = performance.now();
    const { manifest } = await readState(null, { stats: true, manifest: true });
    expect(fake.paths()).toEqual(['/api/workloads', '/api/agents', '/api/history',
        '/api/orchestrator/stats', '/api/manifest']);
    expect(manifest).toMatchObject({ state: { generation: 1, yaml: 'version: 1' } });
    expect(manifest!.asked).toBeGreaterThanOrEqual(before);
});

test.each([
    [501, "This page requires the 'manifest' extra"], [403, 'not allowed'],
    [404, 'no such command'], [500, 'boom'],
])('reads the rest when the manifest is answered %i, and keeps what was said', async (status, detail) => {
    fake.manifest = { status, body: { detail } };
    const state = await readState(null, { stats: false, manifest: true });
    expect(state.manifest).toMatchObject({ refusal: detail });
    expect(state.agents).toHaveLength(4);
});

test.each([[401, 'locked'], [503, 'offline']])('fails whole when the manifest is answered %i', async (status, kind) => {
    fake.manifest = { status, body: { detail: 'why' } };
    await expect(readState(null, { stats: false, manifest: true })).rejects.toMatchObject({ kind });
});

test('reads the connections after the rest, and only when asked', async () => {
    expect((await read()).connections).toBeNull();
    fake.calls.length = 0;
    const state = await readState(null, { stats: false, connections: true });
    expect(fake.paths()).toEqual(
        ['/api/workloads', '/api/agents', '/api/history', '/api/connections']);
    expect(state.connections).toEqual({ state: { ...connections.body, instance: INSTANCE } });
});

test.each([
    [501, 'of an earlier version'], [403, 'not allowed'],
])('reads the rest when the connections are answered %i, and keeps what was said', async (status, detail) => {
    fake.connections = { status, body: { detail } };
    const state = await readState(null, { stats: false, connections: true });
    expect(state.connections).toEqual({ refusal: detail });
    expect(state.agents).toHaveLength(4);
});

test('connections of another orchestrator are not put with the rest', async () => {
    fake.connections = { status: 200, body: { ...connections.body, instance: 'another' } };
    const state = await readState(null, { stats: false, connections: true });
    expect(state.instance).toBe(INSTANCE);
    expect(state.connections).toBeNull();
});

test.each([[401, 'locked'], [503, 'offline']])('fails whole when the connections are answered %i', async (status, kind) => {
    fake.connections = { status, body: { detail: 'why' } };
    await expect(readState(null, { stats: false, connections: true }))
        .rejects.toMatchObject({ kind });
});

test('reads what the agents report after the rest, and only when asked', async () => {
    expect((await read()).reported).toBeNull();
    fake.calls.length = 0;
    const state = await readState(null, { stats: false, reported: true });
    expect(fake.paths()).toEqual(
        ['/api/workloads', '/api/agents', '/api/history', '/api/reported-state']);
    expect(state.reported).toEqual({ state: reported.body });
});

test.each([
    [501, 'of an earlier version'], [403, 'not allowed'],
])('reads the rest when the reported state is answered %i, and keeps what was said', async (status, detail) => {
    fake.reported = { status, body: { detail } };
    const state = await readState(null, { stats: false, reported: true });
    expect(state.reported).toEqual({ refusal: detail });
    expect(state.agents).toHaveLength(4);
});

test('keeps of an event what the console uses', async () => {
    fake.history = [history([event(1, { data: null })])];
    const [found] = (await read()).events;
    expect(found).toEqual({
        seq: 1, t_wall: NOW - 1, event_name: 'INIT', agent: null, severity: 'INFO',
        category: 'orchestrator', data: {},
    });
});

test('asks for every event since the last one', async () => {
    fake.history = [history(), recordedNext];
    const state = await read(await read());
    const [first, second] = asked();
    expect(first?.get('last')).toBe('1000000');
    expect(first?.has('after_seq')).toBe(false);
    expect(second?.get('last')).toBe('1000000');
    expect(second?.get('after_seq')).toBe(String(last));
    const news = recordedNext.body.data.events;
    expect(news.length).toBeGreaterThan(0);
    expect(seqs(state)).toEqual([...EVENTS, ...news].map(item => item.seq));
});

test('150 events in one reading are all kept', async () => {
    fake.history = [history(), history(events(last + 1, last + 150))];
    const state = await read(await read());
    expect(state.events).toHaveLength(EVENTS.length + 150);
});

test('a new instance starts from scratch', async () => {
    const fresh = history([event(1, { agent: 'new' })], { instance: 'another' });
    fake.history = [history(), fresh];
    const before = await read();
    fake.calls.length = 0;
    const state = await read(before);
    expect(state.instance).toBe('another');
    expect(state.events.map(item => item.agent)).toEqual(['new']);
    expect(asked().map(query => query.get('after_seq'))).toEqual([String(last), null]);
    expect(fake.paths().filter(path => path === '/api/workloads')).toHaveLength(2);
    expect(fake.paths().filter(path => path === '/api/agents')).toHaveLength(2);
});

test('the clock follows the engine, not the browser', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime((NOW + 3 * 3600) * 1000);
    const state = await read();
    expect(Math.abs(engineNow(state) - NOW)).toBeLessThan(1);
    expect(engineNow(state, state.clock.local + 5000)).toBeCloseTo(NOW + 5, 3);
});

test('the clock is taken as soon as the history has arrived', async () => {
    // The number of requests made so far stands for the time.
    const spy = vi.spyOn(performance, 'now').mockImplementation(() => fake.calls.length);
    const state = await readState(null, { stats: true });
    spy.mockRestore();
    expect(state.clock).toEqual({ engine: NOW, local: 3 });
});

const full = (oldest: number) => ({ capacity: 10, current_size: 10, oldest_seq: oldest });

test('a gap drops what was held before', async () => {
    const after = events(100, 109);
    fake.history = [history(events(1, 5)), history(after, { store: full(100) })];
    const state = await read(await read());
    expect(seqs(state)).toEqual(after.map(item => item.seq));
    expect(state.since).toBe(after[0]!.t_wall);
    expect(asked()).toHaveLength(2);
});

test('a full store that lost nothing is not a gap', async () => {
    fake.history = [history(events(1, 5)), history(events(6, 8), { store: full(6) })];
    const state = await read(await read());
    expect(seqs(state)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect(state.since).toBeNull();
});

test('since is null while the store has dropped nothing', async () => {
    fake.history = [history(events(1, 10), { store: full(1) })];
    expect((await read()).since).toBeNull();
});

test('since is the oldest event of the store that dropped some, and stays', async () => {
    const beat = event(2, { event_name: 'agent_heartbeat', agent: 'a', t_wall: NOW - 500 });
    const kept = [event(40, { t_wall: NOW - 100 }), ...events(41, 49)];
    fake.history = [
        history([beat, ...kept], { store: full(40) }),
        history([event(50)], { store: full(41) }),
    ];
    const first = await read();
    expect(first.since).toBe(NOW - 100);
    expect((await read(first)).since).toBe(NOW - 100);
});

const beat = (seq: number, agent: string) =>
    event(seq, { event_name: 'agent_heartbeat', agent });

test('heartbeats do not pile up', async () => {
    fake.history = [
        history([event(1), beat(2, 'a'), beat(3, 'a'), beat(4, 'b')]),
        history([beat(5, 'a'), beat(6, 'b')]),
        history([beat(7, 'a'), beat(8, 'b')]),
    ];
    const state = await read(await read(await read()));
    expect(seqs(state)).toEqual([1, 5, 6, 7, 8]);
});

test('forgets nothing for its age', async () => {
    fake.history = [
        history([event(1, { t_wall: NOW - 3 * 86_400 })]),
        history([], { now: NOW + 86_400 }),
    ];
    const first = await read();
    expect(seqs(await read(first))).toEqual([1]);
    expect(first.since).toBeNull();
});

test.each([
    [25, '1 d 1 h'], [62, '2 d 14 h'], [72, '3 d'],
])('read %i hours later, what was recorded still tells of the workloads', async (hours, uptime) => {
    const started = EVENTS.find(item =>
        item.event_name === 'agent_registered' && item.agent === 'collector')!.t_wall;
    const ended = EVENTS.find(item =>
        item.event_name === 'agent_terminated' && item.agent === 'nightly-report')!.t_wall;
    const now = started + hours * 3600;
    fake.history = [history(EVENTS, { now })];
    const state = await read();
    expect(state.events).toHaveLength(EVENTS.length);
    const runs = buildRuns(state.events, state.agents);
    const report = state.workloads.find(item => item.name === 'nightly-report')!;
    expect(jobRow(report, runs, now).chip).toBe(time(ended, now));
    const own = runs.find(run => run.agent === 'collector' && run.to === null)!;
    expect(duration(now - own.from!)).toBe(uptime);
    expect(runName(own, 'collector', false, now))
        .toBe(`collector, revision 1, running since ${time(started, now)}`);
    // What failed days ago is history, not a failure to tell, nor a line.
    const groups = arrange(runs, state.workloads);
    expect(openFailures(state.workloads, groups, now)).toEqual([]);
    expect(visible(groups, now, 86_400).map(group => group.name)).not.toContain('cleanup');
});

test('keeps at most 20 000 events, and says from when', async () => {
    const many = events(1, 20_010).map(item => ({ ...item, t_wall: NOW - 30_000 + item.seq }));
    fake.history = [history(many)];
    const state = await read();
    expect(state.events).toHaveLength(20_000);
    expect(state.events[0]?.seq).toBe(11);
    expect(state.since).toBe(many[10]!.t_wall);
});

test('a reading without news gives the same events', async () => {
    fake.history = [history(), history([])];
    const first = await read();
    expect((await read(first)).events).toBe(first.events);
    fake.history = [history([])];
    const empty = await read();
    expect((await read(empty)).events).toBe(empty.events);
});

test('the last seq read is always there', async () => {
    expectTypeOf<EngineState['lastSeq']>().toEqualTypeOf<number>();
    expect((await read()).lastSeq).toBe(last);
    fake.history = [history([])];
    expect((await read()).lastSeq).toBe(0);
});

test('notes when it sees ended a Job that it had seen without a result', async () => {
    const answer = fetch;
    let results: (string | null)[] = [null, 'succeeded'];
    vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => (
        path === '/api/workloads'
            ? Response.json({ status: 'success', data: { workloads: results.map((result, i) => ({
                workload_id: `job-${i}`, result, starting: 0, active: 0, stopping: 0,
            })) } })
            : answer(path, init)));
    const first = await read();
    // Ended before the console ever saw it: nobody knows when.
    expect(first.endedSeen).toEqual({});
    results = ['cancelled', 'succeeded'];
    const second = await read(first);
    expect(second.endedSeen).toEqual({ 'job-0': second.clock.engine });
    // What was noted stays, with the time it had.
    fake.history = [history([], { now: NOW + 60 })];
    const third = await read(second);
    expect(third.clock.engine).not.toBe(second.clock.engine);
    expect(third.endedSeen).toEqual(second.endedSeen);
});
