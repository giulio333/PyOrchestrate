import { expect, test } from 'vitest';
import { arrange, buildRuns, slotWaiters } from '../timeline/runs';
import { job, log, T, workload } from '../timeline/fake';
import { headline } from './headline';
import { deploymentRow, jobRow } from './lines';
import { awaited, whyWaiting } from './waiting';
import { deploymentNote, jobWords, scaleView } from './workloadPage';

const db = { name: 'db', reason: 'is not ready' };
const migrate = { name: 'migrate', reason: 'has not ended' };
const NONE = { ready: 0, active: 0, available: 0, queued: 1, instance_revisions: [] };
const api = workload('api', { ...NONE, waiting_for: [db, migrate] });

test('names what is waited for, or how many they are', () => {
    expect(awaited(workload('api', { waiting_for: [db] }))).toBe('db');
    expect(awaited(api)).toBe('db and migrate');
    expect(awaited(workload('api', { waiting_for: [db, migrate, db] }))).toBe('3 workloads');
    expect(whyWaiting(api)).toBe('db is not ready, migrate has not ended');
});

test('an orchestrator that does not tell has nothing to wait for', () => {
    expect(awaited(workload('api'))).toBeNull();
    expect(whyWaiting(workload('api'))).toBe('');
});

test('what waits for a workload does not wait for a slot', () => {
    expect(slotWaiters(api)).toBe(0);
    expect(slotWaiters({ ...api, waiting_for: [] })).toBe(1);
});

test('a Deployment says it everywhere', () => {
    expect(deploymentRow(api)).toMatchObject({
        detail: 'Waiting for db and migrate', state: '0 of 1',
    });
    expect(headline({ workloads: [api], failures: [], now: T }))
        .toEqual({ note: 'api is waiting for db and migrate' });
    expect(deploymentNote(undefined, api, T))
        .toEqual({ note: 'Waiting: db is not ready, migrate has not ended' });
    const label = scaleView({
        workload: api, workloads: [api], slots: { used: 0, total: 4 }, chosen: null,
        sent: { target: 1, read: true },
    }).label;
    expect(label).toBe('Waiting for db and migrate');
});

test('a replica that starts meanwhile is told first', () => {
    const more = workload('api', { desired_replicas: 3, queued: 1, starting: 1, waiting_for: [db] });
    expect(headline({ workloads: [more], failures: [], now: T }).note).toMatch(/is starting/);
});

test('a failure does not hide why it does not start again', () => {
    const past = log();
    past.start(T - 20, 'api', api);
    past.end(T - 10, 'api', api, 'failed');
    const group = arrange(buildRuns(past.events, []), [api])[0]!;
    const { note, tone, more } = deploymentNote(group, api, T);
    expect(note).toBe('boom');
    expect(more).toMatch(/^Failed at .*\. Waiting: db is not ready, migrate has not ended$/);
    expect(tone).toBe('bad');
});

test('a Job says it too, also in the pause before a retry', () => {
    const report = job('report', {
        ...NONE, waiting_for: [db], attempts_started: 0, next_retry_delay: 3,
    });
    expect(jobRow(report, [], T)).toMatchObject({ mark: 'waiting', detail: 'Waiting for db' });
    expect(jobWords(report, [], T)).toMatchObject({ fact: 'Waiting', note: 'db is not ready' });
});
