import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';
import type { Workload } from '../api/types';
import { job, log, T, workload } from '../timeline/fake';
import { arrange, buildRuns } from '../timeline/runs';
import { headline, openFailures } from './headline';

beforeEach(() => vi.stubEnv('TZ', 'UTC'));
afterEach(() => vi.unstubAllEnvs());

type Log = ReturnType<typeof log>;
const web = workload('web');
const down = workload('web', { ready: 0, available: 0 });
const tell = (past: Log, now: number, ...workloads: Workload[]) => {
    return headline({ workloads, failures: open(past, now, ...workloads), now });
};
const open = (past: Log, now: number, ...workloads: Workload[]) =>
    openFailures(workloads, arrange(buildRuns(past.events, []), workloads), now);
const fine = { note: 'All workloads are fine', tone: 'good' };
const bad = (note: string) => ({ note, tone: 'bad' });

test('says when there is no workload', () => {
    expect(tell(log(), T)).toEqual({ note: 'No workloads yet' });
});

test('says that all is fine', () => {
    expect(tell(log(), T, web, job('report', { result: 'succeeded' }))).toEqual(fine);
});

test('a failure is open for five minutes, and every open one is told', () => {
    const api = workload('api', { workload_id: 'ffff' });
    const past = log();
    past.start(T - 100, 'web', web);
    past.start(T - 100, 'api', api);
    past.end(T - 20, 'web', web, 'failed');
    past.end(T - 10, 'api', api, 'failed');
    expect(tell(past, T, web, api)).toEqual(bad('2 workloads need attention: web, api'));
    expect(tell(past, T + 280, web, api)).toEqual(bad('api failed at 11:59'));
    expect(tell(past, T + 290, web, api)).toEqual(fine);
});

test('names three workloads at most, in the order of the list', () => {
    const past = log();
    const all = ['a', 'b', 'c', 'd', 'e'].map(name => workload(name, { workload_id: name }));
    for (const item of all.toReversed()) {
        past.start(T - 100, item.name, item);
        past.end(T - 10, item.name, item, 'failed');
    }
    expect(tell(past, T, ...all))
        .toEqual(bad('5 workloads need attention: a, b, c and 2 more'));
});

/** Failures one after the other: each run lasts 20 s, after a pause. */
function looping(...pauses: number[]) {
    const past = log();
    let t = T;
    for (const pause of pauses) {
        past.start(t + pause, 'web', web);
        t += pause + 20;
        past.end(t, 'web', web, 'failed');
    }
    return { past, last: t };
}

describe('a Deployment is failing', () => {
    const failing = (past: Log, now: number, item = web) => open(past, now, item)[0]?.failing;

    it('while it keeps failing, also when its replicas are all up', () => {
        const { past, last } = looping(0, 1);
        expect(failing(past, last + 1)).toBe(true);
        past.start(last + 2, 'web', web);
        expect(open(past, last + 10, web))
            .toEqual([{
                name: 'web', at: last, reason: 'boom', count: 2, since: T + 20, failing: true,
            }]);
    });

    it('counts a series from its first failure, and a run that lasted closes it', () => {
        const { past, last } = looping(0, 1, 2);
        expect(open(past, last + 1, web)[0]).toMatchObject({ count: 3, since: T + 20 });
        past.start(last + 10, 'web', web);
        past.end(last + 310, 'web', web, 'failed');
        expect(open(past, last + 311, web)[0])
            .toMatchObject({ count: 1, since: last + 310, at: last + 310 });
    });

    it('not after one failure that it recovered from', () => {
        const { past, last } = looping(0);
        past.start(last + 1, 'web', web);
        expect(failing(past, last + 10)).toBe(false);
    });

    it('after one failure, as long as nothing takes the place of the replica', () => {
        const { past, last } = looping(0);
        expect(failing(past, last + 1, down)).toBe(true);
        expect(failing(past, last + 1, web)).toBe(false);
    });

    it('not when two replicas failed once each', () => {
        const two = workload('web', { desired_replicas: 2, ready: 2, active: 2, available: 2 });
        const past = log();
        for (const name of ['web', 'web-b']) past.start(T, name, two);
        for (const name of ['web', 'web-b']) past.end(T + 20, name, two, 'failed');
        for (const name of ['web', 'web-b']) past.start(T + 21, name, two);
        expect(failing(past, T + 30, two)).toBe(false);
    });

    it('through the longest pause, until a retry has lasted five minutes', () => {
        const { past, last } = looping(0, 256);
        past.start(last + 300, 'web', web);
        expect(failing(past, last + 310)).toBe(true);
        expect(failing(past, last + 599)).toBe(true);
        expect(open(past, last + 600, web)).toEqual([]);
    });

    it('not when the failure before was more than an hour earlier', () => {
        const { past, last } = looping(0, 3600);
        past.start(last + 1, 'web', web);
        expect(failing(past, last + 10)).toBe(false);
    });
});

test('stays open while the replica is missing or has just come back', () => {
    const past = log();
    past.start(T - 100, 'web', web);
    past.end(T, 'web', web, 'failed');
    expect(tell(past, T + 3599, down)).toEqual(bad('web failed at 12:00'));
    past.start(T + 1, 'web', web);
    expect(tell(past, T + 300, down)).toEqual(bad('web failed at 12:00'));
    expect(tell(past, T + 301, down)).toEqual({ note: 'web is starting 1 replica' });
    expect(tell(past, T + 300, web)).toEqual(fine);
});

// Two quick failures yesterday, then a replica that stayed up.
function recovered(): Log {
    const past = log();
    for (const t of [T - 90_000, T - 89_980]) {
        past.start(t, 'web', web);
        past.end(t + 10, 'web', web, 'failed');
    }
    past.start(T - 89_960, 'web', web);
    return past;
}

test.each([
    ['a free slot', true, { active: 2, ready: 1 }, 'web is starting 1 replica'],
    ['no free slot', false, { queued: 1 }, '1 replica of web is waiting for a slot'],
])('a crash loop of yesterday stays resolved after a scale with %s', (_, launched, numbers, note) => {
    const past = recovered();
    if (launched) past.start(T - 5, 'web-b', web);
    const scaled = workload('web', { desired_replicas: 2, ...numbers });
    expect(tell(past, T, scaled)).toEqual({ note });
});

test('a failure that nothing followed is told for an hour of a shortfall', () => {
    const past = log();
    past.start(T - 10, 'web', web);
    past.end(T, 'web', web, 'failed');
    expect(tell(past, T + 59 * 60, down)).toEqual(bad('web failed at 12:00'));
    expect(tell(past, T + 61 * 60, down)).toEqual({ note: 'web is starting 1 replica' });
});

test('a crash loop still going stays red', () => {
    const past = log();
    past.start(T - 10, 'web', web);
    past.end(T, 'web', web, 'failed');
    past.start(T + 30, 'web', web);
    past.end(T + 40, 'web', web, 'failed');
    past.start(T + 250, 'web', web);
    // The second failure is past its 300 s, the retry it leads to is not.
    expect(tell(past, T + 400, down)).toEqual(bad('web failed at 12:00'));
});

test.each([
    ['a day old', 90_000], ['an hour old', 3600],
])('a failure %s does not come back when a new replica takes its free row', (_, age) => {
    const past = log();
    past.start(T - age - 10, 'web', web);
    past.end(T - age, 'web', web, 'failed');
    past.start(T - 5, 'web-b', web);
    const scaled = workload('web', { desired_replicas: 2 });
    expect(tell(past, T, scaled)).toEqual({ note: 'web is starting 1 replica' });
});

test('a failure just under an hour old is told while the next run is young', () => {
    const past = log();
    past.start(T - 3609, 'web', web);
    past.end(T - 3599, 'web', web, 'failed');
    past.start(T - 5, 'web-b', web);
    expect(tell(past, T, down)).toEqual(bad('web failed at 11:00'));
});

test('a scale of today does not bring back an error of yesterday', () => {
    const past = log();
    past.start(T - 90_000, 'web', web);
    past.end(T - 86_000, 'web', web, 'failed');
    past.start(T - 85_999, 'web', web);
    past.start(T - 5, 'web-b', web);
    const scaled = workload('web', { desired_replicas: 2 });
    expect(tell(past, T, scaled)).toEqual({ note: 'web is starting 1 replica' });
});

test('an agent that dies every 10 s keeps the headline red, also while ready', () => {
    const past = log();
    for (let t = T - 600; t < T; t += 10) {
        past.start(t, 'web', web);
        past.end(t + 8, 'web', web, 'failed');
    }
    past.start(T, 'web', web);
    expect(tell(past, T + 1, web)).toEqual(bad('web failed at 11:59'));
});

test('failures of a workload removed or created again do not count', () => {
    const past = log();
    past.start(T - 10, 'web', web);
    past.end(T - 1, 'web', web, 'failed');
    expect(tell(past, T, workload('api'))).toEqual(fine);
    expect(tell(past, T, workload('web', { workload_id: 'ffff' }))).toEqual(fine);
});

test('a job that failed within the hour is told as a failure', () => {
    const report = job('report', { result: 'failed' });
    const past = log();
    past.start(T - 10, 'report', report);
    past.end(T, 'report', report, 'failed');
    expect(tell(past, T + 3599, report)).toEqual(bad('report failed at 12:00'));
    expect(tell(past, T + 3600, report)).toEqual({ note: '1 job failed' });
});

test.each(['cancelled', 'unconfirmed'])(
    'a job whose last attempt ended %s failed when that one ended', outcome => {
        const report = job('report', { result: 'failed' });
        const past = log();
        past.start(T - 9000, 'report', report);
        past.end(T - 8000, 'report', report, 'failed');
        past.start(T - 100, 'report', report);
        past.end(T, 'report', report, outcome);
        expect(tell(past, T + 1, report)).toEqual(bad('report failed at 12:00'));
    },
);

test('an attempt of a job that will be retried is not a failure', () => {
    const past = log();
    past.start(T - 10, 'report', job('report'));
    past.end(T, 'report', job('report'), 'failed');
    expect(tell(past, T + 1, job('report'))).toEqual(fine);
});

test('a job and a deployment that failed are told together', () => {
    const report = job('report', { result: 'failed', workload_id: 'ffff' });
    const past = log();
    past.start(T - 100, 'web', web);
    past.start(T - 100, 'report', report);
    past.end(T - 90, 'report', report, 'failed');
    past.end(T - 30, 'web', web, 'failed');
    expect(tell(past, T, web, report))
        .toEqual(bad('2 workloads need attention: web, report'));
});

test('counts the jobs that failed long ago, or at an unknown time', () => {
    const jobs = [job('a', { result: 'failed' }), job('b', { result: 'failed' })];
    expect(tell(log(), T, ...jobs)).toEqual({ note: '2 jobs failed' });
});

test.each([
    [{ template_revision: 3, ready: 0, instance_revisions: [{ revision: 2, instances: 1 }] },
        'web is moving to revision 3'],
    [{ desired_replicas: 3, stopping: 1 }, 'web is starting 2 replicas'],
    [{ desired_replicas: 0, ready: 0, stopping: 1 }, 'web is stopping 1 replica'],
    [{ desired_replicas: 1, stopping: 2 }, 'web is stopping 2 replicas'],
])('a deployment that has not settled: %o', (changes, note) => {
    const later = workload('later', { desired_replicas: 9 });
    const failed = job('report', { result: 'failed' });
    expect(tell(log(), T, workload('web', changes), later, failed)).toEqual({ note });
});

// Two replicas of which some are still on revision 1, everything in place.
const behind: Partial<Workload> = {
    template_revision: 2, desired_replicas: 2, active: 2, ready: 2, available: 2,
    instance_revisions: [{ revision: 1, instances: 1 }, { revision: 2, instances: 1 }],
};

test('replicas only pinned to an older revision are not moving', () => {
    const pinned = workload('web', {
        ...behind, instance_revisions: [{ revision: 1, instances: 2 }],
    });
    expect(tell(log(), T, pinned)).toEqual(fine);
    const api = workload('api', { desired_replicas: 2 });
    expect(tell(log(), T, pinned, api)).toEqual({ note: 'api is starting 1 replica' });
});

test.each([
    ['a replica starting', { active: 1, ready: 1, available: 1, starting: 1 }],
    ['the pause after a new replica is ready', { available: 1 }],
    ['a replica waiting for a slot', { active: 1, ready: 1, available: 1, queued: 1 }],
    ['an old replica stopping', { active: 1, ready: 1, available: 1, stopping: 1 }],
])('a rollout with %s is moving', (_, numbers) => {
    expect(tell(log(), T, workload('web', { ...behind, ...numbers })))
        .toEqual({ note: 'web is moving to revision 2' });
});

test.each([
    [{ ready: 0, active: 0, queued: 1 }, '1 replica of web is waiting for a slot'],
    [{ desired_replicas: 4, ready: 1, active: 1, queued: 3 },
        '3 replicas of web are waiting for a slot'],
    // Some start and some wait: the ones starting are told.
    [{ desired_replicas: 4, ready: 1, active: 1, starting: 2, queued: 1 },
        'web is starting 2 replicas'],
    // In the pause before a retry what is queued waits for its time.
    [{ ready: 0, active: 0, queued: 1, next_retry_delay: 3 }, 'web is starting 1 replica'],
])('a deployment short of replicas: %o', (changes, note) => {
    expect(tell(log(), T, workload('web', changes))).toEqual({ note });
});
