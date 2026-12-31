import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';
import type { Workload } from '../api/types';
import { job, log, T, workload } from '../timeline/fake';
import { buildRuns } from '../timeline/runs';
import { deploymentRow, jobRow, orderJobs } from './lines';

beforeEach(() => vi.stubEnv('TZ', 'UTC'));
afterEach(() => vi.unstubAllEnvs());

const web = (changes: Partial<Workload> = {}) => workload('web', {
    desired_replicas: 3, ready: 3, active: 3, available: 3,
    template_revision: 5, instance_revisions: [{ revision: 5, instances: 3 }], ...changes,
});

test('a settled Deployment is ready', () => {
    expect(deploymentRow(web())).toEqual({
        desired: 3, ready: 3, chip: '×3', detail: 'Revision 5', state: 'Ready', tone: 'good',
    });
});

test('says what runs, pinned replicas and mixes included', () => {
    const at = (...revisions: number[]) => deploymentRow(web({
        instance_revisions: revisions.map(revision => ({ revision, instances: 1 })),
    })).detail;
    expect(at(4)).toBe('Revision 4');
    expect(at(4, 5)).toBe('Revisions 4 and 5');
    expect(at(3, 4, 5)).toBe('Revisions 3, 4 and 5');
});

const failed = (failing: boolean, reason: string | null = 'OSError: no\nroute') =>
    ({ name: 'web', at: T, reason, count: 1, since: T, failing });

test('a Deployment that keeps failing says so and why, with every replica up too', () => {
    expect(deploymentRow(web(), failed(true))).toEqual({
        desired: 3, ready: 3, chip: '×3', detail: 'OSError: no route', state: 'Failing',
        tone: 'bad',
    });
    expect(deploymentRow(web({ ready: 0, available: 0 }), failed(true, null)))
        .toMatchObject({ detail: 'Revision 5', state: 'Failing' });
});

test('a Deployment that recovered from a failure is ready, and one scaled to 0 stopped', () => {
    expect(deploymentRow(web(), failed(false))).toMatchObject({ state: 'Ready', tone: 'good' });
    expect(deploymentRow(web({ desired_replicas: 0 }), failed(true)))
        .toMatchObject({ state: 'Stopped' });
});

test('a Deployment on its way counts what is ready, bad with an open failure', () => {
    const moving = web({ ready: 1, available: 1 });
    expect(deploymentRow(moving)).toMatchObject({ state: '1 of 3', tone: 'moving' });
    expect(deploymentRow(moving, failed(false))).toMatchObject({ state: '1 of 3', tone: 'bad' });
    expect(deploymentRow({ ...moving, queued: 2 }).detail).toBe('2 waiting for a slot');
    // Replicas in a backoff count as queued, but no slot is what they wait for.
    expect(deploymentRow({ ...moving, queued: 2, next_retry_delay: 4 }).detail)
        .toBe('Revision 5');
});

test('a Deployment scaled to 0 is stopped', () => {
    const none = web({
        desired_replicas: 0, ready: 0, active: 0, available: 0, instance_revisions: [],
    });
    expect(deploymentRow(none)).toEqual({
        desired: 0, ready: 0, chip: '×0', detail: 'Revision 5', state: 'Stopped', tone: 'plain',
    });
});

const report = (changes: Partial<Workload> = {}) => job('report', changes);

function ran(outcome: string | null, changes: Partial<Workload> = {}, now = T + 100) {
    const item = report(changes);
    const past = log();
    past.start(T, 'report', item);
    if (outcome) past.end(T + 86, 'report', item, outcome);
    return jobRow(item, buildRuns(past.events, []), now);
}

test('a running Job says since when and for how long', () => {
    expect(ran(null)).toEqual({
        mark: 'running', chip: '12:00', detail: '1 min 40 s', state: 'Running', tone: 'plain',
    });
});

test('a running Job has the percentage it reported, and no other has', () => {
    expect(ran(null, { progress: 63 })).toMatchObject({ state: 'Running', progress: 63 });
    expect(ran(null, { progress: 0 })).toMatchObject({ progress: 0 });
    expect(ran(null, { progress: 63, queued: 1 })).not.toHaveProperty('progress');
    expect(ran('succeeded', { progress: 63, result: 'succeeded' }))
        .not.toHaveProperty('progress');
});

test('a Job that never ran says so, and nothing else', () => {
    expect(jobRow(report({ start: 'manual', runs_started: 0, active: 0 }), [], T))
        .toEqual({ mark: 'idle', state: 'Never run', tone: 'plain' });
});

test('a waiting Job says for what', () => {
    expect(ran(null, { queued: 1 })).toEqual({
        mark: 'waiting', detail: 'Waiting for a slot', state: 'Waiting', tone: 'plain',
    });
    // As the orchestrator reports a backoff: what waits counts as queued too.
    expect(ran('failed', { queued: 1, active: 0, next_retry_delay: 2 })).toEqual({
        mark: 'waiting', detail: 'Next attempt soon', state: 'Waiting', tone: 'plain',
    });
});

test('a Job on its second attempt is running', () => {
    const item = report({ queued: 0, active: 1, attempts_started: 2 });
    const past = log();
    past.start(T, 'report', item);
    past.end(T + 1, 'report', item, 'failed');
    past.start(T + 2, 'report', item);
    expect(jobRow(item, buildRuns(past.events, []), T + 7)).toMatchObject({
        detail: '5 s', state: 'Running',
    });
});

test('an ended Job says when, and how long or why', () => {
    expect(ran('succeeded', { result: 'succeeded' })).toEqual({
        mark: 'done', chip: '12:01', detail: '1 min 26 s', state: 'Done', tone: 'plain',
    });
    expect(ran('failed', { result: 'failed', reason: 'RuntimeError: disk\nfull' })).toEqual({
        mark: 'failed', chip: '12:01', detail: 'RuntimeError: disk full', state: 'Failed',
        tone: 'bad',
    });
    expect(ran('cancelled', { result: 'cancelled' })).toEqual({
        mark: 'stopped', chip: '12:01', state: 'Stopped', tone: 'plain',
    });
});

test('without its run in the history a Job has no chip and no duration', () => {
    expect(jobRow(report({ result: 'succeeded' }), [], T))
        .toEqual({ mark: 'done', state: 'Done', tone: 'plain' });
    expect(jobRow(report(), [], T)).toEqual({ mark: 'running', state: 'Running', tone: 'plain' });
});

test('does not take the run of a Job that had the name before', () => {
    const past = log();
    past.start(T, 'report', report({ workload_id: 'aaaa' }));
    const runs = buildRuns(past.events, []);
    expect(jobRow(report({ workload_id: 'bbbb' }), runs, T).chip).toBeUndefined();
});

describe('orderJobs', () => {
    const done = (name: string) => job(name, { result: 'succeeded' });
    /** Ended jobs, each with its end as so many seconds before T. */
    const order = (ends: Record<string, number>, ...jobs: Workload[]) =>
        orderedSeeing({}, ends, ...jobs);
    /** The same, with when the console saw some of them end. */
    const orderedSeeing = (
        seen: Record<string, number>, ends: Record<string, number>, ...jobs: Workload[]
    ) => {
        const past = log();
        for (const item of jobs) {
            const ago = ends[item.name];
            if (ago === undefined) continue;
            past.start(T - ago - 10, item.name, item);
            past.end(T - ago, item.name, item, 'stopped');
        }
        const ended = Object.fromEntries(jobs.filter(item => item.name in seen)
            .map(item => [item.workload_id, T - seen[item.name]!]));
        const { shown, older } = orderJobs(jobs, buildRuns(past.events, []), ended, T);
        const names = (list: Workload[]) => list.map(item => item.name);
        return [names(shown), names(older)];
    };
    const six = ['a', 'b', 'c', 'd', 'e', 'f'];

    it('puts those without a result first, then the newest end', () => {
        const jobs = [done('old'), done('new'), job('running'), job('waiting', { queued: 1 })];
        expect(order({ old: 500, new: 100 }, ...jobs))
            .toEqual([['running', 'waiting', 'new', 'old'], []]);
    });

    it('puts those that never ran between the open and the ended ones, never folded', () => {
        const idle = (name: string) => job(name, { runs_started: 0 });
        const ends = Object.fromEntries(six.map((name, i) => [name, 100 * (i + 1)]));
        expect(order(ends, idle('x'), ...six.map(done), idle('y'), job('running')))
            .toEqual([['running', 'x', 'y', 'a', 'b', 'c', 'd', 'e'], ['f']]);
    });

    it('folds what is beyond five ended ones', () => {
        const ends = Object.fromEntries(six.map((name, i) => [name, 100 * (i + 1)]));
        expect(order(ends, job('running'), ...six.map(done)))
            .toEqual([['running', 'a', 'b', 'c', 'd', 'e'], ['f']]);
    });

    it('never folds a job that failed less than an hour ago', () => {
        const ends = Object.fromEntries(six.map((name, i) => [name, 100 * (i + 1)]));
        const failed = (name: string) => job(name, { result: 'failed' });
        const jobs = [...six.map(done), failed('lately'), failed('long-ago')];
        expect(order({ ...ends, lately: 3599, 'long-ago': 3600 }, ...jobs))
            .toEqual([['a', 'b', 'c', 'd', 'e', 'lately'], ['f', 'long-ago']]);
    });

    it('takes a job whose end is not known for the oldest', () => {
        expect(order({ a: 9000 }, done('forgotten'), done('a'))[0]).toEqual(['a', 'forgotten']);
    });

    const ends = Object.fromEntries(six.map((name, i) => [name, 100 * (i + 1)]));
    /** An ended job that no run of the history is of, with an id of its own. */
    const unrun = (name: string, result: 'failed' | 'cancelled' | 'succeeded') =>
        job(name, { result, workload_id: `id-of-${name}` });

    it('takes a job without a run for ended when the console saw it end', () => {
        const jobs = [...six.map(done), unrun('gave-up', 'cancelled')];
        expect(orderedSeeing({ 'gave-up': 1 }, ends, ...jobs))
            .toEqual([['gave-up', 'a', 'b', 'c', 'd'], ['e', 'f']]);
    });

    it('prefers the end the history has to the moment the console saw it', () => {
        expect(orderedSeeing({ f: 0 }, ends, ...six.map(done))[1]).toEqual(['f']);
    });

    it('never folds a failure whose time is not known', () => {
        const jobs = [...six.map(done), unrun('lost', 'failed'), unrun('forgotten', 'succeeded')];
        expect(order(ends, ...jobs))
            .toEqual([['a', 'b', 'c', 'd', 'e', 'lost'], ['f', 'forgotten']]);
    });

    it('folds a failure it saw end once that is an hour old', () => {
        const jobs = [...six.map(done), unrun('gave-up', 'failed')];
        expect(orderedSeeing({ 'gave-up': 3600 }, ends, ...jobs)[1]).toEqual(['f', 'gave-up']);
    });
});
