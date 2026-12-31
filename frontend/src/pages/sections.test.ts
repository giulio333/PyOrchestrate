import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';
import type { Workload } from '../api/types';
import { job, log, T, workload } from '../timeline/fake';
import { arrange, buildRuns, type Group } from '../timeline/runs';
import { openFailures } from './headline';
import { lineOf, pitchOf, sectionsOf } from './sections';

beforeEach(() => vi.stubEnv('TZ', 'UTC'));
afterEach(() => vi.unstubAllEnvs());

const web = (changes: Partial<Workload> = {}) => workload('web', {
    workload_id: 'web', desired_replicas: 1, ready: 1, active: 1, available: 1, ...changes,
});

function sections(past: ReturnType<typeof log>, ...workloads: Workload[]) {
    const runs = buildRuns(past.events, []);
    const failures = new Map(openFailures(workloads, arrange(runs, workloads), T)
        .map(failure => [failure.name, failure]));
    const { attention, deployments, jobs } = sectionsOf(
        workloads, { failures, runs, seen: {}, now: T });
    const names = (items: Workload[]) => items.map(item => item.name);
    return {
        attention: names(attention), deployments: names(deployments),
        jobs: [...names(jobs.shown), ...names(jobs.older)], count: jobs.count,
    };
}

describe('the sections', () => {
    it('have what fails first, the Deployments before the Jobs, and nothing twice', () => {
        const past = log();
        const report = job('report', { workload_id: 'report', result: 'failed' });
        const done = job('done', { workload_id: 'done', result: 'succeeded' });
        const down = web({ ready: 0, active: 0, available: 0 });
        const api = workload('api', { ...web(), name: 'api', workload_id: 'api' });
        past.start(T - 60, 'report', report);
        past.end(T - 50, 'report', report, 'failed');
        past.start(T - 60, 'web', down);
        past.end(T - 40, 'web', down, 'failed');
        past.start(T - 60, 'done', done);
        past.end(T - 40, 'done', done, 'completed');
        expect(sections(past, report, api, down, done)).toEqual({
            attention: ['web', 'report'], deployments: ['api'], jobs: ['done'], count: 1,
        });
    });

    it('leave a Deployment that recovered where it was', () => {
        const past = log();
        past.start(T - 60, 'web', web());
        past.end(T - 40, 'web', web(), 'failed');
        past.start(T - 39, 'web', web());
        expect(sections(past, web())).toMatchObject({ attention: [], deployments: ['web'] });
    });
});

test('what is under a name leaves out the first revision, and puts the time of a Job first', () => {
    const at = (revision: number) => lineOf(web({
        template_revision: revision, instance_revisions: [{ revision, instances: 1 }],
    }), [], T).detail;
    expect([at(1), at(2)]).toEqual(['', 'Revision 2']);
    const past = log();
    const done = job('done', { workload_id: 'done', result: 'succeeded' });
    past.start(T - 100, 'done', done);
    past.end(T - 10, 'done', done, 'completed');
    expect(lineOf(done, buildRuns(past.events, []), T))
        .toMatchObject({ state: 'Done', detail: expect.stringMatching(/^\d\d:\d\d, 1 min 30 s$/) });
});

test('a running Job that tells how far it is says it in place of its state', () => {
    const line = lineOf(job('backup', { active: 1, runs_started: 1, progress: 63 }), [], T);
    expect(line).toMatchObject({ mark: 'running', progress: 63, state: '63%' });
});

test('the lines are closer the more they are, with room for the crosses', () => {
    const rows = (count: number, failed = false) => ({
        rows: Array.from({ length: count }, (_, place) => ({
            place, runs: [{ outcome: failed ? 'failed' : null }],
        })),
    }) as unknown as Group;
    expect([1, 4, 5, 8, 9, 12].map(count => pitchOf(rows(count)))).toEqual([6, 6, 4, 4, 3, 3]);
    expect([2, 3, 4].map(count => pitchOf(rows(count, true)))).toEqual([13, 13, 8]);
});
