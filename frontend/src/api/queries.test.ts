import {
    environmentManager, focusManager, MutationObserver, QueryClient, QueryObserver,
} from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { setToken } from './client';
import { event, type Fake, fakeFetch, history, INSTANCE, LOGS } from './fake';
import consoleInfo from './fixtures/console.json';
import controlDisabled from './fixtures/error-control-disabled.json';
import wrongToken from './fixtures/error-wrong-token.json';
import workloads from './fixtures/workloads.json';
import type { LogFilters } from './logs';
import {
    askForConnections, askForManifest, askForReported, askForStats, callsQuery, cancelMutation, changeToken,
    classesQuery, consoleQuery, ENGINE_KEY,
    engineError, engineQuery, holdReadings, logsError, logsQuery, runMutation,
    retryDelay, scaleMutation,
} from './queries';
import type { Workload } from './types';

let fake: Fake;
let client: QueryClient;
let stops: (() => void)[];

beforeEach(() => {
    // Without a window query-core would take Node for a server and never poll.
    environmentManager.setIsServer(() => false);
    vi.useFakeTimers();
    fake = fakeFetch();
    client = new QueryClient();
    client.mount();
    stops = [];
});

afterEach(() => {
    stops.forEach(stop => stop());
    client.unmount();
    client.clear();
    focusManager.setFocused(undefined);
    setToken(null);
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

function watch() {
    const observer = new QueryObserver(client, engineQuery(client));
    stops.push(observer.subscribe(() => {}));
    return observer;
}

const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
const readings = () => fake.paths().filter(path => path === '/api/workloads').length;

test('delay doubles up to 15 s', () => {
    expect([0, 1, 2, 3, 4, 9].map(retryDelay))
        .toEqual([1000, 2000, 4000, 8000, 15000, 15000]);
});

test('reads 1 s after the previous reading has ended', async () => {
    watch();
    await tick();
    expect(readings()).toBe(1);
    await tick(999);
    expect(readings()).toBe(1);
    await tick(1);
    expect(readings()).toBe(2);
});

test('the delay grows without an answer and returns to 1 s', async () => {
    const observer = watch();
    await tick();
    fake.every = 'down';
    await tick(1000);
    for (const delay of [2000, 4000, 8000, 15000, 15000]) {
        const before = readings();
        await tick(delay - 1);
        expect(readings()).toBe(before);
        await tick(1);
        expect(readings()).toBe(before + 1);
    }
    const result = observer.getCurrentResult();
    expect(result.data?.agents).toHaveLength(4);
    expect(result.error).toMatchObject({ kind: 'offline' });
    fake.every = null;
    await tick(15000);
    expect(observer.getCurrentResult().error).toBeNull();
    const before = readings();
    await tick(1000);
    expect(readings()).toBe(before + 1);
});

test('the error stays while a first reading is tried again', async () => {
    fake.every = 'down';
    const observer = watch();
    await tick();
    fake.every = 'hang';
    await tick(4000);
    const result = observer.getCurrentResult();
    expect(result.error).toBeNull();
    expect(engineError(client, result)).toMatchObject({ kind: 'offline' });
});

test('a reading that never ends is given up and tried again', async () => {
    fake.every = 'hang';
    const observer = watch();
    await tick(10_000);
    expect(observer.getCurrentResult().error).toMatchObject({ kind: 'offline' });
    await tick(4000);
    expect(readings()).toBe(2);
});

test('locked stops the polling until the token changes', async () => {
    fake.every = wrongToken;
    const observer = watch();
    await tick();
    watch();
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick(60_000);
    expect(fake.calls).toHaveLength(1);
    expect(observer.getCurrentResult().error).toMatchObject({ kind: 'locked' });
    fake.every = null;
    setToken('right');
    await client.invalidateQueries({ queryKey: ENGINE_KEY });
    expect(observer.getCurrentResult().data?.instance).toBe(INSTANCE);
    const before = readings();
    await tick(1000);
    expect(readings()).toBe(before + 1);
});

test('locked after some data: a caller that mounts reads nothing', async () => {
    watch();
    await tick();
    fake.every = wrongToken;
    await tick(1000);
    const before = fake.calls.length;
    watch();
    await tick(60_000);
    expect(fake.calls).toHaveLength(before);
});

test('one polling for two observers', async () => {
    watch();
    watch();
    await tick();
    expect(fake.calls).toHaveLength(3);
    await tick(1000);
    expect(fake.calls).toHaveLength(6);
});

test('never two readings at once', async () => {
    fake.every = 'hang';
    watch();
    watch();
    await tick(9000);
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick();
    expect(fake.calls).toHaveLength(1);
});

test.each([[true, false], [false, true]])(
    'the statistics are read while one caller asks for them (%s first)',
    async (...order) => {
        const releases: (() => void)[] = [];
        const observers = order.map(stats => {
            if (stats) releases.push(askForStats(client));
            return watch();
        });
        await tick(1000);
        for (let i = 0; i < 3; i += 1) {
            await tick(1000);
            for (const observer of observers) {
                expect(observer.getCurrentResult().data?.stats).toHaveLength(4);
            }
        }
        releases.forEach(release => release());
        await tick(1000);
        expect(observers[0]?.getCurrentResult().data?.stats).toBeNull();
    },
);

test('a hidden tab reads nothing, a visible one reads at once', async () => {
    watch();
    await tick();
    focusManager.setFocused(false);
    await tick(60_000);
    expect(readings()).toBe(1);
    focusManager.setFocused(true);
    await tick();
    expect(readings()).toBe(2);
    await tick(1000);
    expect(readings()).toBe(3);
});

test('a tab opened hidden waits to be seen', async () => {
    focusManager.setFocused(false);
    watch();
    await tick(60_000);
    expect(fake.calls).toHaveLength(0);
    focusManager.setFocused(true);
    await tick();
    expect(readings()).toBe(1);
});

test('the pause of the laptop network does not pause the console', () => {
    expect(engineQuery(client).networkMode).toBe('always');
    expect(consoleQuery(client, 'x').networkMode).toBe('always');
    expect(scaleMutation(client).networkMode).toBe('always');
    expect(cancelMutation(client).networkMode).toBe('always');
    expect(runMutation(client).networkMode).toBe('always');
});

test('scale sends the replicas to the workload, named safely', async () => {
    fake.post = { status: 200, body: { status: 'success', data: workloads.body.data.workloads[0] } };
    const mutation = new MutationObserver(client, scaleMutation(client));
    await mutation.mutate({ name: 'a b?', replicas: 5 });
    expect(fake.calls[0]).toMatchObject({
        path: '/api/workloads/a%20b%3F/scale',
        init: { method: 'POST', body: '{"replicas":5}' },
    });
});

test('a run asks for the job by its name, with the body a browser may send', async () => {
    fake.post = { status: 200, body: { status: 'success', data: workloads.body.data.workloads[0] } };
    await new MutationObserver(client, runMutation(client)).mutate('a/b');
    expect(fake.calls[0]).toMatchObject({
        path: '/api/workloads/a%2Fb/run', init: { method: 'POST', body: '{}' },
    });
});

test.each([
    ['succeeds', { status: 200, body: { status: 'success', data: {} } }],
    ['is refused', controlDisabled],
])('a cancel that %s reads the engine again at once', async (_, answer) => {
    const observer = watch();
    await tick();
    fake.every = 'hang';
    await tick(1000);
    const stale = fake.calls.at(-1)!;
    fake.every = null;
    fake.post = answer;
    fake.history = [history([event(999)])];
    const mutation = new MutationObserver(client, cancelMutation(client));
    const done = mutation.mutate('cleanup').catch(() => {});
    await tick();
    expect(fake.calls.find(call => call.path.endsWith('/cancel'))).toMatchObject({
        path: '/api/workloads/cleanup/cancel', init: { method: 'POST', body: '{}' },
    });
    await done;
    expect(stale.init.signal?.aborted).toBe(true);
    const after = fake.calls.slice(fake.calls.indexOf(stale) + 1);
    expect(after.some(call => call.path === '/api/workloads')).toBe(true);
    // Giving a reading up is not a failure: the next one is 2 s away.
    await tick(1000);
    const before = readings();
    await tick(1000);
    expect(readings()).toBe(before + 1);
    expect(observer.getCurrentResult().data).toBeDefined();
});

test.each([
    ['a scale', () => new MutationObserver(client, scaleMutation(client))
        .mutate({ name: 'web', replicas: 2 })],
    ['a cancel', () => new MutationObserver(client, cancelMutation(client)).mutate('cleanup')],
])('%s refused as locked sends the token no more', async (_, change) => {
    const observer = watch();
    watchConsole();
    await tick();
    fake.post = wrongToken;
    const before = fake.calls.length;
    await change().catch(() => {});
    await tick();
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    watch();
    await tick(60_000);
    expect(fake.calls).toHaveLength(before + 1);
    expect(observer.getCurrentResult().error).toMatchObject({ kind: 'locked' });
    expect(engineError(client, observer.getCurrentResult())).toMatchObject({ kind: 'locked' });
    changeToken(client, 'right');
    await tick();
    expect(observer.getCurrentResult().data?.instance).toBe(INSTANCE);
});

test('a change refused as locked stops the reading in flight', async () => {
    const observer = watch();
    await tick();
    fake.every = 'hang';
    await tick(1000);
    const stale = fake.calls.at(-1)!;
    fake.every = null;
    fake.post = wrongToken;
    await new MutationObserver(client, cancelMutation(client)).mutate('cleanup').catch(() => {});
    const before = fake.calls.length;
    await tick(60_000);
    expect(stale.init.signal?.aborted).toBe(true);
    expect(fake.calls).toHaveLength(before);
    expect(observer.getCurrentResult().error).toMatchObject({ kind: 'locked' });
});

test('a reading given up is not counted as a failure', async () => {
    watch();
    await tick();
    fake.every = 'hang';
    await tick(1000);
    fake.every = null;
    fake.history = ['down'];
    await new MutationObserver(client, cancelMutation(client)).mutate('cleanup');
    await tick();
    const before = readings();
    // One failure, not two.
    await tick(4000);
    expect(readings()).toBe(before + 1);
});

test('the console is read once an instance is known, and again for another', async () => {
    const observer = new QueryObserver(client, consoleQuery(client, undefined));
    stops.push(observer.subscribe(() => {}));
    await tick(5000);
    expect(fake.calls).toHaveLength(0);
    fake.every = consoleInfo;
    observer.setOptions(consoleQuery(client, 'one'));
    await tick(60_000);
    expect(fake.calls).toHaveLength(1);
    expect(observer.getCurrentResult().data).toEqual(consoleInfo.body);
    observer.setOptions(consoleQuery(client, 'two'));
    await tick();
    expect(fake.calls).toHaveLength(2);
});

test('the console is asked again after a failure, more and more rarely', async () => {
    fake.every = 'down';
    const observer = new QueryObserver(client, consoleQuery(client, 'one'));
    stops.push(observer.subscribe(() => {}));
    await tick();
    for (const delay of [1000, 2000, 4000]) {
        const before = fake.calls.length;
        await tick(delay - 1);
        expect(fake.calls).toHaveLength(before);
        await tick(1);
        expect(fake.calls).toHaveLength(before + 1);
    }
    fake.every = consoleInfo;
    await tick(15_000);
    expect(observer.getCurrentResult().data).toEqual(consoleInfo.body);
    const answered = fake.calls.length;
    await tick(60_000);
    expect(fake.calls).toHaveLength(answered);
});

test('a locked console is not asked again', async () => {
    fake.every = wrongToken;
    const observer = new QueryObserver(client, consoleQuery(client, 'one'));
    stops.push(observer.subscribe(() => {}));
    await tick(60_000);
    expect(fake.calls).toHaveLength(1);
});

test.each([
    ['after a reading', null, 1000],
    ['during the backoff, with data', 'down', 2000],
] as const)('a caller that mounts %s reads nothing by itself', async (_, then, due) => {
    watch();
    await tick();
    if (then) {
        fake.every = then;
        await tick(1000);
    }
    const before = fake.calls.length;
    await tick(due - 500);
    watch();
    await tick(499);
    expect(fake.calls).toHaveLength(before);
    // The reading that was due has not been pushed away.
    await tick(1);
    expect(fake.calls.length).toBeGreaterThan(before);
});

test('a caller that mounts during the backoff of a first reading waits too', async () => {
    fake.every = 'down';
    watch();
    await tick();
    await tick(1500);
    watch();
    await tick(499);
    expect(fake.calls).toHaveLength(1);
    await tick(1);
    expect(fake.calls).toHaveLength(2);
});

test('a caller after a while without any is served within 1 s', async () => {
    watch();
    await tick();
    stops.pop()!();
    await tick(60_000);
    expect(readings()).toBe(1);
    watch();
    await tick(1000);
    expect(readings()).toBe(2);
});

function watchConsole() {
    const observer = new QueryObserver(client, consoleQuery(client, INSTANCE));
    stops.push(observer.subscribe(() => {}));
    return observer;
}

test('a locked console is not asked on mount nor on focus', async () => {
    fake.every = wrongToken;
    watchConsole();
    await tick();
    watchConsole();
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick(60_000);
    expect(fake.calls).toHaveLength(1);
});

const sentWith = (from: number) => fake.calls.slice(from).map(call =>
    [call.path.split('?')[0], new Headers(call.init.headers).get('Authorization')]);

test('another token reads everything again, without the old error', async () => {
    fake.every = wrongToken;
    setToken('first');
    const engine = watch();
    const info = watchConsole();
    await tick();
    const shown = () => engineError(client, engine.getCurrentResult());
    expect(shown()).toMatchObject({ kind: 'locked' });

    let before = fake.calls.length;
    changeToken(client, 'second');
    expect(shown()).toBeNull();
    await tick(60_000);
    expect(shown()).toMatchObject({ kind: 'locked' });
    expect(sentWith(before).sort()).toEqual(
        [['/api/console', 'Bearer second'], ['/api/workloads', 'Bearer second']]);

    fake.every = null;
    before = fake.calls.length;
    changeToken(client, 'right');
    expect(shown()).toBeNull();
    await tick();
    expect(engine.getCurrentResult().data?.instance).toBe(INSTANCE);
    expect(info.getCurrentResult().data).toEqual(consoleInfo.body);
    expect(sentWith(before)).toHaveLength(4);
});

test('another token forgets the failures of the one before', async () => {
    fake.every = 'down';
    const observer = watch();
    await tick(20_000);
    changeToken(client, 'other');
    expect(engineError(client, observer.getCurrentResult())).toBeNull();
    await tick();
    const before = readings();
    await tick(4000);
    expect(readings()).toBe(before + 1);
});

const asked = () => fake.paths().filter(path => path === '/api/console').length;

/** The engine and the console, both read once. */
async function watchBoth() {
    watch();
    watchConsole();
    await tick();
    expect(asked()).toBe(1);
}

test('the console is read again at the return to the tab', async () => {
    await watchBoth();
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick();
    expect(asked()).toBe(2);
});

test('the console is read again when the engine answers after failures', async () => {
    await watchBoth();
    fake.every = 'down';
    await tick(1000);
    expect(asked()).toBe(1);
    fake.every = null;
    await tick(4000);
    expect(asked()).toBe(2);
    await tick(10_000);
    expect(asked()).toBe(2);
});

test('the console is read again when a change is refused', async () => {
    await watchBoth();
    fake.every = controlDisabled;
    const scale = new MutationObserver(client, scaleMutation(client));
    await scale.mutate({ name: 'web', replicas: 2 }).catch(() => {});
    await tick();
    expect(asked()).toBe(2);
});

test('a refused change does not ask a locked console again', async () => {
    fake.every = wrongToken;
    watchConsole();
    await tick();
    fake.every = controlDisabled;
    const scale = new MutationObserver(client, scaleMutation(client));
    await scale.mutate({ name: 'web', replicas: 2 }).catch(() => {});
    await tick();
    expect(asked()).toBe(1);
});

test('a token the engine refuses is not sent again for the console', async () => {
    await watchBoth();
    fake.every = wrongToken;
    await tick(1000);
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick();
    expect(asked()).toBe(1);
});

const manifests = () => fake.paths().filter(path => path === '/api/manifest').length;

test('the manifest is read at once when asked for, and until nobody asks', async () => {
    const observer = watch();
    await tick();
    expect(manifests()).toBe(0);
    const stop = askForManifest(client);
    await tick();
    expect([readings(), manifests()]).toEqual([2, 1]);
    expect(observer.getCurrentResult().data?.manifest).toMatchObject({ state: { generation: 1 } });
    // Another caller finds it there.
    askForManifest(client)();
    await tick();
    expect(manifests()).toBe(1);
    await tick(1000);
    expect(manifests()).toBe(2);
    stop();
    await tick(4000);
    expect(manifests()).toBe(2);
    expect(observer.getCurrentResult().data?.manifest).toBeNull();
});

test('a manifest asked for with a refused token is not read', async () => {
    watch();
    await tick();
    fake.every = wrongToken;
    await tick(1000);
    const before = fake.calls.length;
    askForManifest(client);
    await tick(10_000);
    expect(fake.calls).toHaveLength(before);
});

const maps = () => fake.paths().filter(path => path === '/api/connections').length;

test('the connections are read at once when asked for, and until nobody asks', async () => {
    const observer = watch();
    await tick();
    expect(maps()).toBe(0);
    const stop = askForConnections(client);
    await tick();
    expect([readings(), maps(), manifests()]).toEqual([2, 1, 0]);
    expect(observer.getCurrentResult().data?.connections).toMatchObject({ state: { refused: [] } });
    await tick(1000);
    expect(maps()).toBe(2);
    stop();
    await tick(4000);
    expect(maps()).toBe(2);
    expect(observer.getCurrentResult().data?.connections).toBeNull();
});

test('what the agents report is read with the rest, until nobody asks', async () => {
    const reports = () => fake.paths().filter(path => path === '/api/reported-state').length;
    // Asked before the connections, it is part of the reading that those start.
    watch();
    await tick();
    const stop = askForReported(client);
    askForConnections(client);
    await tick();
    expect([readings(), reports(), maps()]).toEqual([2, 1, 1]);
    await tick(1000);
    expect(reports()).toBe(2);
    stop();
    await tick(2000);
    expect([reports(), maps()]).toEqual([2, 4]);
});

test('the connections are not read while the readings are held', async () => {
    watch();
    await tick();
    const release = holdReadings(client);
    askForConnections(client);
    await tick(10_000);
    expect(maps()).toBe(0);
    release();
    await tick();
    expect(maps()).toBe(1);
});

describe('the calls to the Services', () => {
    const asked = () => fake.calls.filter(call => call.path.includes('CAPABILITY_INVOKED')).length;
    function watchCalls() {
        const observer = new QueryObserver(client, callsQuery(client, INSTANCE));
        stops.push(observer.subscribe(() => {}));
    }

    test('are asked every second, and less and less without an answer', async () => {
        watchCalls();
        await tick();
        await tick(3000);
        expect(asked()).toBe(4);
        fake.every = { status: 503, body: { detail: 'Cannot connect' } };
        await tick(1000);
        expect(asked()).toBe(5);
        // After 2, 4, 8 and 15 seconds, and not every 2.
        await tick(29_500);
        expect(asked()).toBe(9);
    });

    test('wait while the orchestrator is busy with one command', async () => {
        watchCalls();
        await tick();
        const release = holdReadings(client);
        const before = asked();
        await tick(20_000);
        expect(asked()).toBe(before);
        release();
        await tick(1000);
        expect(asked()).toBeGreaterThan(before);
    });
});

test('readings wait while the orchestrator is busy with one command', async () => {
    const observer = watch();
    await tick();
    fake.every = 'hang';
    await tick(1000);
    expect(readings()).toBe(2);
    fake.every = null;
    // The one under way is given up, without being a failure.
    const release = holdReadings(client);
    await tick();
    expect(fake.calls.at(-1)!.init.signal?.aborted).toBe(true);
    const before = fake.calls.length;
    await tick(30_000);
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick(1000);
    expect(fake.calls).toHaveLength(before);
    expect(engineError(client, observer.getCurrentResult())).toBeNull();
    release();
    await tick();
    expect(readings()).toBe(3);
    await tick(1000);
    expect(readings()).toBe(4);
});

const classReadings = () => fake.paths().filter(path => path === '/api/agent-classes').length;

test('the classes are read again only when the workloads they are of change', async () => {
    const [first, ...others] = workloads.body.data.workloads as Workload[];
    const observer = new QueryObserver(client, classesQuery(INSTANCE, [first!, ...others]));
    stops.push(observer.subscribe(() => {}));
    const reading = async (instance: string, changes: Partial<Workload> = {}) => {
        observer.setOptions(classesQuery(instance, [{ ...first!, ...changes }, ...others]));
        await tick();
        return classReadings();
    };
    await tick();
    expect(observer.getCurrentResult().data?.classes).toHaveLength(5);
    expect(await reading(INSTANCE)).toBe(1);
    expect(await reading(INSTANCE, { ready: 0, active: 0, queued: 3 })).toBe(1);
    const at = (...revisions: number[]) =>
        ({ instance_revisions: revisions.map((revision, i) => ({ revision, instances: i + 1 })) });
    expect(await reading(INSTANCE, at(1, 2))).toBe(2);
    expect(await reading(INSTANCE, at(2))).toBe(3);
    expect(await reading(INSTANCE, { instance_revisions: [{ revision: 2, instances: 9 }] })).toBe(3);
    expect(await reading(INSTANCE, { ...at(2), spec_version: 9 })).toBe(4);
    expect(await reading(INSTANCE, { ...at(2), spec_version: 9, workload_id: 'other' })).toBe(5);
    expect(await reading('another', { ...at(2), spec_version: 9, workload_id: 'other' })).toBe(6);
});

test('a refusal of the classes is an answer, and no answer is asked again', async () => {
    fake.every = controlDisabled;
    const observer = new QueryObserver(client, classesQuery(INSTANCE, []));
    stops.push(observer.subscribe(() => {}));
    await tick(60_000);
    expect(classReadings()).toBe(1);
    expect(observer.getCurrentResult().error).toMatchObject({ kind: 'refused' });
    fake.every = 'down';
    void observer.refetch();
    await tick();
    fake.every = null;
    await tick(15_000);
    expect(observer.getCurrentResult()).toMatchObject({ error: null, data: { classes: { length: 5 } } });
});

test('opening a page reads the classes again: Services and Routes are not watched', async () => {
    const open = async () => {
        const observer = new QueryObserver(client, classesQuery(INSTANCE, []));
        const stop = observer.subscribe(() => {});
        await tick();
        stop();
        return classReadings();
    };
    expect([await open(), await open()]).toEqual([1, 2]);
});

const FILTERS: LogFilters = { workload: '', agent: '', level: '', text: '' };
const logReadings = () => fake.calls.map(call => call.path)
    .filter(path => path.startsWith('/api/logs'));

function watchLogs(filters = FILTERS) {
    const observer = new QueryObserver(client, logsQuery(client, filters));
    stops.push(observer.subscribe(() => {}));
    return observer;
}

test('the logs are read every second, going on from the reading before', async () => {
    const observer = watchLogs();
    await tick();
    expect(logReadings()).toEqual(['/api/logs']);
    await tick(999);
    expect(logReadings()).toHaveLength(1);
    await tick(1);
    expect(logReadings()[1]).toBe('/api/logs?after_seq=19&after_count=19');
    expect(observer.getCurrentResult().data?.items.length).toBeGreaterThan(19);
    // Nobody else reads them.
    watch();
    stops.shift()!();
    const before = logReadings().length;
    await tick(5000);
    expect(logReadings()).toHaveLength(before);
});

test('other filters are read from the start', async () => {
    const observer = watchLogs();
    await tick(1000);
    observer.setOptions(logsQuery(client, { ...FILTERS, level: 'error' }));
    await tick();
    expect(logReadings().at(-1)).toBe('/api/logs?min_level=ERROR');
    // Back to those of before: what was held is gone, and no hole is made up.
    observer.setOptions(logsQuery(client, FILTERS));
    await tick();
    expect(logReadings().at(-1)).toBe('/api/logs');
});

test('no logs are read for a tab that is hidden, and at once when it is back', async () => {
    watchLogs();
    await tick();
    focusManager.setFocused(false);
    await tick(60_000);
    expect(logReadings()).toHaveLength(1);
    focusManager.setFocused(true);
    await tick();
    expect(logReadings()).toHaveLength(2);
});

test('the logs wait while the orchestrator is busy with one command', async () => {
    const observer = watchLogs();
    await tick();
    fake.every = 'hang';
    await tick(1000);
    fake.every = null;
    const release = holdReadings(client);
    await tick();
    expect(fake.calls.at(-1)!.init.signal?.aborted).toBe(true);
    await tick(30_000);
    expect(logReadings()).toHaveLength(2);
    expect(logsError(client, observer.getCurrentResult())).toBeNull();
    release();
    await tick(1000);
    expect(logReadings().length).toBeGreaterThan(2);
    const before = logReadings().length;
    await tick(1000);
    expect(logReadings()).toHaveLength(before + 1);
});

const refusal = { status: 403, body: { detail: 'The orchestrator does not allow logs' } };

test('the logs are asked less often while there is an error', async () => {
    fake.logs = [refusal];
    watchLogs();
    await tick();
    for (const delay of [2000, 4000, 8000, 15_000, 15_000]) {
        const before = logReadings().length;
        await tick(delay - 1);
        expect(logReadings()).toHaveLength(before);
        await tick(1);
        expect(logReadings()).toHaveLength(before + 1);
    }
    fake.logs = [{ status: 200, body: LOGS }];
    await tick(15_000);
    const before = logReadings().length;
    await tick(1000);
    expect(logReadings()).toHaveLength(before + 1);
});

test('why there are no logs is still known while they are asked again', async () => {
    fake.logs = [refusal];
    const observer = watchLogs();
    await tick();
    const reason = () => logsError(client, observer.getCurrentResult())?.message;
    expect(reason()).toBe(refusal.body.detail);
    fake.every = 'hang';
    await tick(4000);
    expect(observer.getCurrentResult().error).toBeNull();
    expect(reason()).toBe(refusal.body.detail);
});

test('the logs are read at once when the orchestrator answers again', async () => {
    // Half a second apart, or the two would be asked again at the same moments.
    watchLogs();
    await tick(500);
    watch();
    await tick();
    fake.every = 'down';
    // The logs have just failed again, and would wait 15 s; the engine is asked in half a one.
    await tick(29_600);
    fake.every = null;
    const before = logReadings().length;
    await tick(300);
    expect(logReadings()).toHaveLength(before);
    await tick(200);
    expect(logReadings()).toHaveLength(before + 1);
    await tick(1000);
    expect(logReadings()).toHaveLength(before + 2);
});

test('no logs are asked with a token that is refused, until it is another', async () => {
    fake.logs = [wrongToken];
    watchLogs();
    await tick(60_000);
    expect(logReadings()).toHaveLength(1);
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await tick(5000);
    expect(logReadings()).toHaveLength(1);
    fake.logs = [{ status: 200, body: LOGS }];
    changeToken(client, 'another');
    await tick(1000);
    expect(logReadings().length).toBeGreaterThan(1);
});
