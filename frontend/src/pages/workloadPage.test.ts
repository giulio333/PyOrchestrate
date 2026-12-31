import { describe, expect, it } from 'vitest';
import { ApiError } from '../api/client';
import { job, workload } from '../timeline/fake';
import type { Group, Run } from '../timeline/runs';
import { settingsOf } from './settingLines';
import { deploymentNote, editedNote, jobWords, refusal, scaleView, zeroQuestion } from './workloadPage';

const NOW = new Date(2026, 11, 23, 14, 12).getTime() / 1000;
const deployment = (more: Parameters<typeof workload>[1] = {}) => workload('collector', {
    desired_replicas: 3, ready: 3, available: 3, active: 3, ...more,
});
/** The count state.ts makes of the slots held. */
const held = (workloads: ReturnType<typeof workload>[], total: number) => ({
    total,
    used: workloads.reduce((sum, item) => sum + item.starting + item.active + item.stopping, 0),
});

/** Of 8 slots, the replicas of collector and one of another workload hold some. */
const view = (more: Parameters<typeof workload>[1] = {}, chosen: number | null = null,
    sent: Parameters<typeof scaleView>[0]['sent'] = null, total = 8) => {
    const own = deployment(more);
    const workloads = [own, workload('publisher')];
    return scaleView({ workload: own, workloads, slots: held(workloads, total), chosen, sent });
};

describe('scaleView', () => {
    it('offers nothing before a value is chosen', () => {
        expect(view()).toEqual({
            value: 3, max: 7, label: 'Scale', ready: false,
            left: '4 worker slots left for other workloads',
        });
    });

    it('counts the slots the chosen value would leave', () => {
        expect(view({}, 6).left).toBe('1 worker slot left for other workloads');
        expect(view({}, 7)).toMatchObject({ label: 'Scale to 7', left: 'No worker slots left' });
        expect(view({}, 2).left).toBe('5 worker slots left for other workloads');
    });

    it('counts as taken what is queued, starting or stopping', () => {
        expect(view({ desired_replicas: 5, queued: 2 }).max).toBe(7);
        // queued without a retry pause: it waits for a slot.
        expect(view({ desired_replicas: 5, starting: 2 }).max).toBe(7);
        expect(view({ desired_replicas: 1, active: 1, stopping: 2 }).max).toBe(5);
    });

    it('takes a slot for each replica of its own that waits, also for a retry', () => {
        // Of 8: two of its own and one of publisher are held, the third waits its time.
        const retrying = { ready: 2, active: 2, available: 2, queued: 1, next_retry_delay: 3 };
        expect(view(retrying)).toMatchObject({
            max: 7, left: '4 worker slots left for other workloads',
        });
        expect(view(retrying, 7).left).toBe('No worker slots left');
    });

    it('keeps a choice the free slots no longer allow, and does not send it', () => {
        const others = (replicas: number) => {
            const own = deployment();
            const workloads = [own, workload('other', { active: replicas })];
            return scaleView({
                workload: own, workloads, slots: held(workloads, 11), chosen: 11, sent: null,
            });
        };
        expect(others(0)).toMatchObject({ label: 'Scale to 11', ready: true });
        expect(others(4)).toMatchObject({
            value: 11, max: 7, label: 'Scale to 11', ready: false,
            left: 'Only 4 worker slots are free',
        });
        expect(others(7).left).toBe('Only 1 worker slot is free');
        expect(others(8).left).toBe('No worker slots are free');
    });

    it('takes no slot for what waits for a retry', () => {
        const own = deployment();
        const retrying = workload('job', { active: 0, queued: 1, next_retry_delay: 3 });
        const workloads = [own, retrying];
        const slots = held(workloads, 8);
        expect(scaleView({ workload: own, workloads, slots, chosen: null, sent: null }).max)
            .toBe(8);
    });

    it('never goes below what is already asked for', () => {
        expect(view({}, null, null, 3))
            .toMatchObject({ max: 3, left: 'No worker slots left' });
    });

    it('says what was asked until a later reading', () => {
        expect(view({}, 5, { target: 5, read: false }))
            .toMatchObject({ value: 5, label: 'Scale to 5', ready: false });
    });

    it('then says what the orchestrator does', () => {
        const sent = { target: 5, read: true };
        expect(view({ desired_replicas: 5 }, null, sent).label).toBe('Starting 2 replicas');
        expect(view({ desired_replicas: 5, ready: 4 }, null, sent).label)
            .toBe('Starting 1 replica');
        expect(view({ desired_replicas: 1, stopping: 2 }, null, sent).label)
            .toBe('Stopping 2 replicas');
        expect(view({}, null, sent)).toMatchObject({ label: 'Scale', ready: false });
    });

    it('tells the replicas that wait for a slot from those starting', () => {
        const sent = { target: 5, read: true };
        const waiting = { desired_replicas: 5, queued: 2 };
        expect(view(waiting, null, sent).label).toBe('Waiting for a slot');
        expect(view({ desired_replicas: 5, starting: 1, queued: 1 }, null, sent).label)
            .toBe('Starting 1 replica');
        expect(view({ ...waiting, next_retry_delay: 3 }, null, sent).label)
            .toBe('Starting 2 replicas');
    });
});

describe('zeroQuestion', () => {
    const question = 'Scale collector to 0? None of its replicas will run.';
    const ends = `${question} Nothing else is running, so the orchestrator may end.`;
    const ask = (...others: ReturnType<typeof workload>[]) =>
        zeroQuestion(deployment(), [deployment(), ...others]);

    it('says when nothing else is left to run', () => {
        expect(ask()).toBe(ends);
        expect(ask(workload('publisher', { desired_replicas: 0 }),
            job('report', { result: 'succeeded' }), job('old', { result: 'failed' }))).toBe(ends);
        expect(ask(job('idle', { runs_started: 0 }))).toBe(ends);
    });

    it('asks only, while something else is to run', () => {
        expect(ask(workload('publisher'))).toBe(question);
        expect(ask(job('export'))).toBe(question);
    });
});

const run = (more: Partial<Run>): Run => ({
    id: 'a', agent: 'collector', workload: 'collector', workloadId: null, isJob: false,
    revision: 1, from: NOW - 600, to: null, outcome: null, reason: null, ...more,
});
const moved = (from: number) => [
    run({ to: from - 1, outcome: 'stopped' }), run({ id: `b${from}`, revision: 2, from }),
];
const group = (rows: Run[][]): Group => ({
    name: 'collector', isJob: false, waiting: 0, folded: 0,
    rows: rows.map((runs, place) => ({ place, runs })),
});
const second = {
    template_revision: 2, instance_revisions: [{ revision: 2, instances: 3 }],
};

describe('deploymentNote', () => {
    it('tells when the last replica moved, not when one was added', () => {
        const rows = [moved(NOW - 300), moved(NOW - 240), [run({ revision: 2, from: NOW - 60 })]];
        expect(deploymentNote(group(rows), deployment(second), NOW))
            .toEqual({ note: 'Revision 2, rolled out at 14:08', tone: 'good' });
    });

    it('keeps the time of the rollout when a later scale lands on a freed row', () => {
        const rows = [
            moved(NOW - 600),
            // Its old run left the row free, and three minutes later a scale filled it.
            [run({ to: NOW - 590, outcome: 'stopped' }), run({ revision: 2, from: NOW - 420 })],
        ];
        expect(deploymentNote(group(rows), deployment(second), NOW))
            .toEqual({ note: 'Revision 2, rolled out at 14:02', tone: 'good' });
    });

    it('takes a replica that began within 60 s after the last older one ended', () => {
        const rows = [
            [run({ to: NOW - 300, outcome: 'stopped' })],
            [run({ agent: 'b', revision: 2, from: NOW - 240 })],
        ];
        expect(deploymentNote(group(rows), deployment(second), NOW).note)
            .toBe('Revision 2, rolled out at 14:08');
    });

    it('says only the revision when the rollout cannot be told', () => {
        const later = [
            [run({ to: NOW - 300, outcome: 'stopped' })],
            [run({ agent: 'b', revision: 2, from: NOW - 100 })],
        ];
        const open = [...moved(NOW - 300)];
        const elsewhere = [[run({ to: NOW - 301, workloadId: 'another' })],
            [run({ agent: 'b', revision: 2, from: NOW - 300 })]];
        for (const rows of [later, [open, [run({ agent: 'c' })]], elsewhere]) {
            expect(deploymentNote(group(rows), deployment(second), NOW))
                .toEqual({ note: 'Revision 2' });
        }
    });

    it('says only the revision when no replica is seen to move', () => {
        const rows = [[run({ revision: 2 })]];
        expect(deploymentNote(group(rows), deployment(second), NOW))
            .toEqual({ note: 'Revision 2' });
        expect(deploymentNote(undefined, deployment(), NOW)).toEqual({ note: 'Revision 1' });
    });

    it('claims no rollout while older replicas are kept', () => {
        const pinned = deployment({
            template_revision: 2, instance_revisions: [{ revision: 1, instances: 3 }],
        });
        expect(deploymentNote(group([moved(NOW - 60)]), pinned, NOW))
            .toEqual({ note: 'Revision 1' });
    });

    it('puts an open failure first, then what is going on', () => {
        const failed = group([[run({ to: NOW - 60, outcome: 'failed' })]]);
        const starting = deployment({ ready: 2, available: 2 });
        expect(deploymentNote(failed, starting, NOW))
            .toEqual({ note: 'Failed at 14:11', tone: 'bad' });
        expect(deploymentNote(undefined, starting, NOW))
            .toEqual({ note: 'collector is starting 1 replica' });
    });

    it('says why it failed, and under it how many times in a row', () => {
        const runs = [
            run({ from: NOW - 600, to: NOW - 580, outcome: 'failed', reason: 'OSError: no\nroute' }),
            run({ agent: 'b', from: NOW - 570, to: NOW - 550, outcome: 'failed',
                reason: 'OSError: no\nroute' }),
            run({ agent: 'c', from: NOW - 100, to: NOW - 60, outcome: 'failed',
                reason: 'OSError: no\nroute' }),
        ];
        expect(deploymentNote(group([runs]), deployment(), NOW)).toEqual({
            note: 'OSError: no route', tone: 'bad', more: '3 failures since 14:02, last at 14:11',
        });
        expect(deploymentNote(group([runs.slice(2)]), deployment(), NOW))
            .toMatchObject({ note: 'OSError: no route', more: 'Failed at 14:11' });
    });
});

describe('jobWords', () => {
    const job = (more: Parameters<typeof workload>[1] = {}) =>
        workload('export', {
            workload_type: 'job', desired_replicas: null, runs_started: 1, ...more,
        });
    const attempt = (more: Partial<Run>) => run({ workload: 'export', isJob: true, ...more });
    const ended = attempt({ to: NOW - 514, outcome: 'done' });

    it('tells how far the Job is', () => {
        expect(jobWords(job({ runs_started: 0 }), [], NOW)).toEqual({ fact: 'Never run', note: '' });
        expect(jobWords(job(), [attempt({ from: NOW - 300 })], NOW))
            .toEqual({ fact: 'Running', note: 'Since 14:07' });
        expect(jobWords(job({ next_retry_delay: 1, queued: 1 }), [], NOW))
            .toEqual({ fact: 'Waiting', note: 'Next attempt soon' });
        expect(jobWords(job({ result: 'succeeded' }), [ended], NOW))
            .toEqual({ fact: 'Done', note: 'Ran 1 min 26 s, done at 14:03' });
        expect(jobWords(job({ result: 'cancelled' }), [ended], NOW))
            .toEqual({ fact: 'Stopped', note: 'At 14:03' });
        expect(jobWords(job({ result: 'unconfirmed', reason: 'no\nanswer' }), [ended], NOW))
            .toEqual({ fact: 'Unconfirmed', note: 'No answer, at 14:03' });
        expect(jobWords(job({ result: 'failed', reason: 'disk full' }), [ended], NOW))
            .toEqual({ fact: 'Failed', note: 'Disk full, at 14:03', tone: 'bad' });
    });

    it('tells the percentage the Job reported', () => {
        const running = [attempt({ from: NOW - 300 })];
        expect(jobWords(job({ progress: 63 }), running, NOW))
            .toEqual({ fact: 'Running, 63%', note: 'Since 14:07', progress: 63 });
        expect(jobWords(job({ progress: 0 }), running, NOW))
            .toEqual({ fact: 'Running, 0%', note: 'Since 14:07', progress: 0 });
        // Between two attempts, and once it is done, it says nothing of it.
        expect(jobWords(job({ progress: 63, next_retry_delay: 1, queued: 1 }), [], NOW))
            .toEqual({ fact: 'Waiting', note: 'Next attempt soon' });
        expect(jobWords(job({ progress: 63, result: 'succeeded' }), [ended], NOW))
            .toEqual({ fact: 'Done', note: 'Ran 1 min 26 s, done at 14:03' });
        expect(jobWords(
            job({ progress: 63, result: 'failed', reason: 'disk full' }), [ended], NOW))
            .toEqual({ fact: 'Failed', note: 'Disk full, at 14:03, reached 63%', tone: 'bad' });
    });
});

describe('settingsOf', () => {
    const state = {
        view: {
            configMaps: { site: { source: { string: 'floor-2' }, other: { text: '1\n' } } },
            deployments: {
                collector: {
                    agent: 'Collector', config: { interval: { text: '10.0\n' } },
                    configRefs: { source: { configMap: 'site' }, n: { configMap: 'site', key: 'other' } },
                },
            },
        },
        code_only: [
            { path: ['deployments', 'collector', 'config', 'clock'], text: 'monotonic' },
            { path: ['deployments', 'collector', 'plugin'], text: null },
            { path: ['deployments', 'other', 'config'], text: null },
        ],
    };

    it('lists the agent, the values, the references and what only the code knows', () => {
        expect(settingsOf(state, 'collector', 'deployments')).toEqual([
            { label: 'Agent', value: 'Collector' },
            { label: 'interval', value: '10.0' },
            { label: 'source', value: 'floor-2', map: 'site' },
            { label: 'n', value: '1', map: 'site' },
            { label: 'clock', value: 'monotonic' },
            { label: 'plugin', value: 'Set in code' },
        ]);
    });

    it('is null for a name the manifest has no Deployment of', () => {
        expect(settingsOf(state, 'constructor', 'deployments')).toBeNull();
    });
});

it('does not say a change failed when no answer came', () => {
    expect(refusal(new ApiError('offline', 0, 'No answer from the server')))
        .toBe('No answer. The orchestrator may have done it: the figures here will tell.');
    expect(refusal(new ApiError('refused', 409, 'no'))).toBe('no');
});

describe('the settings of a Job that changed', () => {
    const edited = (changes: Parameters<typeof job>[1] = {}) =>
        editedNote(job('a', { edited_since_run: true, ...changes }));

    it('are for the next run, after one that ended or while one goes on', () => {
        expect(edited({ result: 'failed' })).toBe('Settings changed since this run');
        expect(edited({ result: null })).toBe('Settings changed: the next run uses them');
    });

    it('are said of nothing else', () => {
        expect(edited({ edited_since_run: false, result: 'failed' })).toBeNull();
        expect(edited({ runs_started: 0, result: null })).toBeNull();
        expect(editedNote(workload('a'))).toBeNull();
    });
});
