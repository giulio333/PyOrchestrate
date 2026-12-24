import { expect, test } from 'vitest';
import { keepGone } from './linger';
import type { Group, Run } from './runs';

const run = (id: string): Run => ({
    id, agent: id, workload: 'w', workloadId: null, isJob: false, revision: 1,
    from: 0, to: null, outcome: null, reason: null,
});
const group = (name: string, rows: [number, string[]][]): Group => ({
    name, isJob: false, waiting: 0, folded: 0,
    rows: rows.map(([place, ids]) => ({ place, runs: ids.map(run) })),
});
const told = (groups: ReturnType<typeof keepGone>) => groups.map(item => [
    item.name, item.until !== null,
    item.rows.map(row => [row.place, row.until !== null, row.runs.map(one => one.id)]),
]);
const first = keepGone([], [group('a', [[0, ['1']], [1, ['2']], [2, ['3']]]), group('b', [[0, ['4']]])],
    { until: 10, runs: false });

test('keeps a row and a group that left where they were, until their time', () => {
    const next = [group('a', [[0, ['1']], [2, ['3']]])];
    expect(told(keepGone(first, next, { until: 400, runs: false }))).toEqual([
        ['a', false, [[0, false, ['1']], [1, true, ['2']], [2, false, ['3']]]],
        ['b', true, [[0, true, ['4']]]],
    ]);
});

test('takes back a row that returns while it closes', () => {
    const gone = keepGone(first, [group('a', [[0, ['1']]])], { until: 400, runs: false });
    const back = keepGone(gone, [group('a', [[0, ['1']], [1, ['5']]])], { until: 500, runs: false });
    expect(told(back)[0]).toEqual(
        ['a', false, [[0, false, ['1']], [1, false, ['5']], [2, true, ['3']]]]);
});

test('keeps the runs that left a row only while the range slides', () => {
    const before = keepGone([], [group('a', [[0, ['1', '2']]])], { until: 10, runs: false });
    const next = [group('a', [[0, ['2', '3']]])];
    expect(told(keepGone(before, next, { until: 400, runs: true }))[0]![2])
        .toEqual([[0, false, ['1', '2', '3']]]);
    expect(told(keepGone(before, next, { until: 400, runs: false }))[0]![2])
        .toEqual([[0, false, ['2', '3']]]);
});
