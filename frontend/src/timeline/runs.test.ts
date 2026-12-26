import { expect, test } from 'vitest';
import agents from '../api/fixtures/agents.json';
import history from '../api/fixtures/history.json';
import workloads from '../api/fixtures/workloads.json';
import type { Agent, HistoryEvent, Workload } from '../api/types';
import { job, live, log, T, workload } from './fake';
import {
    arrange, buildRuns, collapse, type Group, retries, type Run, runKind, visible,
} from './runs';

const web = workload('web');
const agentsOf = (group: Group | undefined) =>
    group?.rows.map(row => row.runs.map(run => run.agent));
const rowsOf = (history_: ReturnType<typeof log>, ...of: Workload[]) =>
    agentsOf(arrange(buildRuns(history_.events, []), of)[0]);

test('a run goes from its registration to its end', () => {
    const past = log();
    past.start(T, 'web', web);
    past.add(T + 1, 'agent_started', 'web', {});
    past.end(T + 9, 'web', web, 'failed');
    expect(buildRuns(past.events, [])).toEqual([{
        id: 'web#1', agent: 'web', workload: 'web', workloadId: web.workload_id,
        isJob: false, revision: 1, from: T, to: T + 9, outcome: 'failed', reason: 'boom',
    }]);
});

test.each([
    ['succeeded', 'done'], ['failed', 'failed'],
    ['cancelled', 'stopped'], ['unconfirmed', 'stopped'],
])('an attempt %s is %s', (told, outcome) => {
    const past = log();
    past.start(T, 'web', web);
    past.end(T + 1, 'web', web, told);
    expect(buildRuns(past.events, [])[0]?.outcome).toBe(outcome);
});

test('a restart after a failure stays on its row, also with a free row above', () => {
    const past = log();
    past.start(T, 'web-a', web);
    past.start(T, 'web-b', web);
    past.end(T + 10, 'web-a', web);
    past.end(T + 20, 'web-b', web, 'failed');
    past.start(T + 21, 'web-b', web);
    expect(rowsOf(past, web)).toEqual([['web-a'], ['web-b', 'web-b']]);
    const ids = buildRuns(past.events, []).map(run => run.id);
    expect(new Set(ids).size).toBe(3);
});

test('a rollout takes a second row, then reuses the free one', () => {
    const next = workload('web', { template_revision: 2 });
    const past = log();
    past.start(T, 'web-a', web);
    past.start(T, 'web-b', web);
    past.start(T + 10, 'web-c', web, 2);
    past.end(T + 14, 'web-a', web);
    past.start(T + 15, 'web-d', web, 2);
    expect(rowsOf(past, next)).toEqual([['web-a', 'web-d'], ['web-b'], ['web-c']]);
    const [first] = arrange(buildRuns(past.events, []), [next]);
    expect(first?.rows.map(row => row.place)).toEqual([0, 1, 2]);
});

test('a constructor that fails leaves a failed run', () => {
    const past = log();
    past.start(T, 'web', web);
    past.add(T + 1, 'agent_error', 'web', { error_message: 'boom' });
    past.end(T + 1, 'web', web, 'failed');
    expect(buildRuns(past.events, [])).toMatchObject([{ from: T, to: T + 1, outcome: 'failed' }]);
});

test('a job whose start was forgotten keeps its id from alive to failed', () => {
    const report = job('report');
    const agent = live('report', 'report');
    const [alive] = buildRuns([], [agent]);
    expect(alive).toMatchObject({
        id: 'report#?', from: null, to: null, workloadId: null, isJob: false, revision: 1,
    });
    const past = log();
    past.end(T, 'report', report, 'failed');
    const [ended, ...others] = buildRuns(past.events, [agent]);
    expect(others).toEqual([]);
    expect(ended).toMatchObject({
        id: 'report#?', from: null, to: T, outcome: 'failed',
        workloadId: report.workload_id, isJob: true,
    });
});

test('a replica whose start was forgotten and then replaced', () => {
    const past = log();
    past.end(T, 'web-a', web);
    past.start(T + 1, 'web-b', web);
    const runs = buildRuns(past.events, [live('web-b', 'web'), live('web-c', 'web')]);
    expect(runs.map(run => [run.agent, run.from])).toEqual(
        [['web-a', null], ['web-c', null], ['web-b', T + 1]],
    );
    expect(agentsOf(arrange(runs, [web])[0])).toEqual([['web-a', 'web-b'], ['web-c']]);
});

test.each([
    ['web-a', 'web-b'],
    ['web-b', 'web-a'],
])('rows without a start stay where they are, ps listing %s first', (first, second) => {
    const agents = [live(first, 'web'), live(second, 'web')];
    const places = (runs: Run[]) => arrange(runs, [web])[0]?.rows.map(row => row.runs[0]!.agent);
    expect(places(buildRuns([], agents))).toEqual(['web-a', 'web-b']);
    const past = log();
    past.end(T, 'web-b', web);
    const left = agents.filter(agent => agent.agent_name !== 'web-b');
    expect(places(buildRuns(past.events, left))).toEqual(['web-a', 'web-b']);
});

test('an end without start nor workload is ignored, as a dead agent is', () => {
    const past = log();
    past.add(T, 'agent_terminated', 'web', { outcome: 'failed' });
    expect(buildRuns(past.events, [live('web-b', 'web', { alive: false })])).toEqual([]);
});

test('a registration closes the run whose end was lost', () => {
    const past = log();
    past.start(T, 'web', web);
    past.start(T + 5, 'web', web);
    expect(buildRuns(past.events, [])).toMatchObject([
        { to: T + 5, outcome: 'stopped' }, { from: T + 5, to: null, outcome: null },
    ]);
});

test('a cut id and a cut name are compared by what is there', () => {
    const service = workload('report-generator-service');
    const past = log();
    past.add(T, 'agent_registered', 'report-generator-service', {
        workload: 'report-gener...', workload_id: '09e32f41-e9b...',
        workload_type: 'deployment', revision: '1',
    });
    const runs = buildRuns(past.events, []);
    const groups = arrange(runs, [service]);
    expect(groups.map(group => group.name)).toEqual(['report-generator-service']);
    expect(runKind(runs[0]!, service)).toBe('current');
    expect(runKind(runs[0]!, workload('report', { workload_id: 'ffff' }))).toBe('past');
});

test('tells the kind of a run', () => {
    const run = buildRuns([], [live('web', 'web')])[0]!;
    expect(runKind(run, web)).toBe('current');
    expect(runKind(run, job('web'))).toBe('job');
    expect(runKind(run, undefined)).toBe('current');
    expect(runKind(run, workload('web', { template_revision: 2 }))).toBe('past');
    expect(runKind({ ...run, isJob: true }, undefined)).toBe('job');
    expect(runKind({ ...run, workloadId: 'other' }, web)).toBe('past');
});

test('a workload created again shares the group, its old runs are past', () => {
    const again = workload('web', { workload_id: 'b8262b5c-84e3-4200-9f2b-e054b73c6deb' });
    const past = log();
    past.start(T, 'web', web);
    past.end(T + 5, 'web', web);
    past.start(T + 9, 'web', again);
    const runs = buildRuns(past.events, []);
    expect(arrange(runs, [again])).toHaveLength(1);
    expect(runs.map(run => runKind(run, again))).toEqual(['past', 'current']);
});

test('an edit does not make the last run of a Job a past one', () => {
    const edited = job('report', { template_revision: 2, edited_since_run: true });
    const past = log();
    past.start(T, 'report', edited, 1);
    past.end(T + 5, 'report', edited, 'failed', 1);
    const [run] = buildRuns(past.events, []);
    expect(runKind(run!, edited)).toBe('job');
    expect(runKind(run!, { ...edited, workload_id: 'b'.repeat(36) })).toBe('past');
});

test('groups follow the workloads, then the ones that are gone', () => {
    const past = log();
    past.start(T, 'old', job('old'));
    past.start(T + 1, 'older', web);
    const groups = arrange(buildRuns(past.events, []), [job('idle', { queued: 2 })]);
    expect(groups.map(group => [group.name, group.isJob, group.waiting, group.rows.length]))
        .toEqual([['idle', true, 2, 0], ['old', true, 0, 1], ['web', false, 0, 1]]);
});

test('a scale-down keeps the row until it leaves the range', () => {
    const past = log();
    past.start(T, 'web-a', web);
    past.start(T, 'web-b', web);
    past.end(T + 100, 'web-b', web);
    const groups = arrange(buildRuns(past.events, []), [web]);
    expect(agentsOf(visible(groups, T + 900, 900)[0])).toEqual([['web-a'], ['web-b']]);
    const later = visible(groups, T + 1001, 900);
    expect(agentsOf(later[0])).toEqual([['web-a']]);
    expect(later[0]?.rows[0]?.place).toBe(0);
    expect(agentsOf(groups[0])).toHaveLength(2);
});

test('a group without runs in range stays only while something waits', () => {
    const groups = arrange([], [web, job('idle', { queued: 1 })]);
    expect(visible(groups, T, 900).map(group => group.name)).toEqual(['idle']);
});

test('adding events does not move the runs already placed', () => {
    const past = log();
    const places = () => new Map(arrange(buildRuns(past.events, []), [web]).flatMap(group =>
        group.rows.flatMap(row => row.runs.map(run => [run.id, row.place] as const))));
    past.start(T, 'web-a', web);
    past.start(T, 'web-b', web);
    past.end(T + 5, 'web-a', web);
    past.start(T + 6, 'web-c', web);
    const before = places();
    past.end(T + 7, 'web-b', web, 'failed');
    past.start(T + 8, 'web-b', web);
    past.start(T + 9, 'web-d', web);
    for (const [id, place] of before) expect(places().get(id)).toBe(place);
});

test('keeps one run of a slice of a crowded row, a failed one first', () => {
    const past = log();
    const range = 2000; // slices of 10 s
    for (const [from, outcome] of [[0, 'failed'], [2, 'failed'], [4, 'cancelled'],
        [10, 'cancelled'], [12, 'cancelled']] as const) {
        past.start(T + from, 'web', web);
        past.end(T + from + 1, 'web', web, outcome);
    }
    past.start(T + 19, 'web', web);
    past.end(T + 21, 'web', web);
    past.start(T + 22, 'web', web);
    const groups = arrange(buildRuns(past.events, []), [web]);
    const froms = (now: number) => visible(groups, now, range)[0]?.rows[0]?.runs
        .map(run => run.from! - T);
    expect(froms(T + 30)).toEqual([2, 12, 19, 22]);
    expect(froms(T + 33.3)).toEqual([2, 12, 19, 22]);
});

test('a hidden run does not come back when the one of its slice leaves', () => {
    const past = log();
    for (const [from, outcome] of [[1, 'failed'], [7, 'cancelled']] as const) {
        past.start(T + from, 'web', web);
        past.end(T + from + 1, 'web', web, outcome);
    }
    past.start(T + 20, 'web', web);
    const groups = arrange(buildRuns(past.events, []), [web]);
    // The failed run of the first slice ends at T + 2, the hidden one at T + 8.
    const froms = visible(groups, T + 2005, 2000)[0]?.rows[0]?.runs.map(run => run.from! - T);
    expect(froms).toEqual([20]);
});

const rows = (count: number, name: string, failed: number[] = [], newer: number[] = []): Group => ({
    name, isJob: false, waiting: 0, folded: 0,
    rows: Array.from({ length: count }, (_, place) => ({
        place,
        runs: [{
            id: `${name}${place}`, agent: `${name}${place}`, workload: name, workloadId: null,
            isJob: false, revision: newer.includes(place) ? 2 : 1, from: T, to: null,
            outcome: failed.includes(place) ? 'failed' : null, reason: null,
        } satisfies Run],
    })),
});
test('a job run again is on the row of the run before, and is no retry of it', () => {
    const [first, again] = [job('report'), job('report', { workload_id: 'b'.repeat(36) })];
    const { events, start, end } = log();
    start(T, 'report', first);
    end(T + 1, 'report', first, 'failed');
    start(T + 3, 'report', first);
    end(T + 4, 'report', first, 'failed');
    start(T + 600, 'report', again);
    const [group, ...others] = arrange(buildRuns(events, []), [again]);
    expect(others).toEqual([]);
    expect(group!.rows).toHaveLength(1);
    const [one, two, three] = group!.rows[0]!.runs;
    expect(retries(one!, two!)).toBe(true);
    expect(retries(two!, three!)).toBe(false);
    expect([one, two, three].map(run => runKind(run!, again))).toEqual(['past', 'past', 'job']);
    // The history may cut an identifier, or have none.
    expect(retries({ ...one!, workloadId: `${one!.workloadId!.slice(0, 9)}...` }, two!)).toBe(true);
    expect(retries({ ...one!, workloadId: null }, two!)).toBe(true);
});

const placesOf = (group: Group | undefined) => group?.rows.map(row => row.place);

test('summarizes 13 replicas, keeping failures and changes of revision', () => {
    const [group] = collapse([rows(13, 'web')]);
    expect(group?.folded).toBe(1);
    expect(placesOf(group)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
    const [kept] = collapse([rows(20, 'web', [19], [15])]);
    expect(placesOf(kept)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15, 19]);
    expect(kept?.folded).toBe(8);
    expect(collapse([rows(12, 'web')])[0]?.folded).toBe(0);
});

test('summarizes 41 rows, the important ones of every group first', () => {
    const groups = [rows(12, 'a'), rows(12, 'b'), rows(12, 'c'), rows(5, 'd', [4])];
    const kept = collapse(groups);
    expect(kept.map(group => group.rows.length)).toEqual([12, 12, 12, 4]);
    expect(placesOf(kept[3])).toEqual([0, 1, 2, 4]);
    expect(kept.map(group => group.folded)).toEqual([0, 0, 0, 1]);
});

test('the limits hold for the important rows too', () => {
    const all = Array.from({ length: 14 }, (_, i) => i);
    const kept = collapse(['a', 'b', 'c', 'd'].map(name => rows(14, name, all)));
    expect(kept.map(group => group.rows.length)).toEqual([12, 12, 12, 4]);
    expect(kept.map(group => group.folded)).toEqual([2, 2, 2, 10]);
});

test('reads the recorded answers', () => {
    const recorded = history.body.data.events as unknown as HistoryEvent[];
    const runs = buildRuns(recorded, agents.body.data.agents as Agent[]);
    const groups = arrange(runs, workloads.body.data.workloads as Workload[]);
    expect(groups.map(group => [group.name, group.rows.length])).toEqual(
        workloads.body.data.workloads.map(found => [found.name, expect.any(Number)]),
    );
    expect(runs.every(run => run.from !== null)).toBe(true);
    expect(runs.find(run => run.agent === 'cleanup')).toMatchObject({
        outcome: 'failed', reason: 'RuntimeError: disk full', isJob: true,
    });
    expect(groups.find(group => group.name === 'collector')?.rows).toHaveLength(3);
});

// The limit is far above what it takes: it is there to catch a quadratic rebuild.
test('rebuilds 20 000 events quickly', () => {
    const past = log();
    for (let i = 0; past.events.length < 20_000; i += 1) {
        past.start(T + i, `web-${i % 40}`, web);
        past.end(T + i + 0.5, `web-${i % 40}`, web, 'failed');
    }
    const began = performance.now();
    collapse(visible(arrange(buildRuns(past.events, []), [web]), T + 10_000, 86_400));
    expect(performance.now() - began).toBeLessThan(1000);
});

test('in the pause before a retry nobody waits for a slot', () => {
    const waiting = (next_retry_delay: number | null) =>
        arrange([], [workload('web', { queued: 2, next_retry_delay })])[0]!.waiting;
    expect(waiting(null)).toBe(2);
    expect(waiting(4)).toBe(0);
});
