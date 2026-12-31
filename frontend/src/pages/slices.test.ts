import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';
import type { Agent, Workload } from '../api/types';
import { job, live, log, T, workload } from '../timeline/fake';
import { buildRuns } from '../timeline/runs';
import { happened } from './happened';
import { ceiling, curve, momentOf, partAt, slicesOf } from './slices';

beforeEach(() => vi.stubEnv('TZ', 'UTC'));
afterEach(() => vi.unstubAllEnvs());

const QUARTER = 900;
const DAY = 86_400;
const web = workload('web');
const api = workload('api', { workload_id: 'ffff' });

type Log = ReturnType<typeof log>;
const cut = (
    past: Log, { now = T, range = QUARTER, since = null as number | null, agents = [] as Agent[] } = {},
) => slicesOf(buildRuns(past.events, agents), happened(past.events), { now, range, since });
const counts = (slices: ReturnType<typeof slicesOf>) => slices.map(({ count }) => count);
/** Up before any range the tests use, so that the parts are those of the range. */
const old = (of: Workload = web) => {
    const past = log();
    past.start(T - 2 * DAY, 'old', of);
    return past;
};

describe('the parts', () => {
    it('are as long as each other, up to now, which may cut the last', () => {
        const now = T + 10;
        const slices = cut(old(), { now });
        expect(slices).toHaveLength(21);
        expect(slices.map(({ key }) => key)).toEqual(
            Array.from({ length: 21 }, (_, i) => T - QUARTER + i * 45));
        expect(slices.at(-2)!.to).toBe(T);
        expect(slices.at(-1)!.to).toBe(now);
    });

    it('keep their place while time goes, and one takes the place of another', () => {
        const keys = (now: number) => cut(old(), { now }).map(({ key }) => key);
        expect(keys(T + 40)).toEqual(keys(T + 1));
        expect(keys(T + 45)).toEqual([...keys(T).slice(1), T + 45]);
    });

    it('start from the first run, when the range starts before it', () => {
        const past = log();
        past.start(T - 100, 'web', web);
        const slices = cut(past, { range: DAY });
        expect(slices[0]!.key).toBe(T - 100);
        expect(slices[1]!.key - slices[0]!.key).toBe(5);
        expect(counts(slices)).toEqual(Array(21).fill(1));
    });

    it('are one when nothing has run, or something just has', () => {
        expect(counts(cut(log()))).toEqual([0]);
        const past = log();
        past.start(T, 'web', web);
        expect(counts(cut(past))).toEqual([1]);
    });

    it('start where the history does, with who ran already', () => {
        const past = log();
        past.start(T - 50, 'web-2', web);
        const slices = cut(past, { since: T - 200, agents: [live('web', 'web'), live('web-2', 'web')] });
        expect(slices[0]!.key).toBe(T - 200);
        expect(slices[0]!.count).toBe(1);
        expect(slices.at(-1)!.count).toBe(2);
    });
});

test('counts the agents that run at the end of each part', () => {
    const past = old();
    past.start(T - 100, 'web-2', web);
    past.end(T - 50, 'web-2', web);
    past.start(T - 44, 'web-3', web);
    expect(counts(cut(past)).slice(-4)).toEqual([2, 1, 2, 2]);
});

test('counts them at the start of each part too, the first when there is something to tell', () => {
    const past = log();
    past.start(T - 100, 'web', web);
    past.start(T - 98, 'web-2', web);
    past.start(T - 98, 'web-3', web);
    expect(cut(past).slice(0, 2)).toMatchObject([{ before: 1, count: 3 }, { before: 3, count: 3 }]);
    expect(cut(old())[0]).toMatchObject({ before: 1, count: 1 });
    expect(cut(log())[0]).toMatchObject({ before: 0, count: 0 });
});

describe('what happened', () => {
    it('is told in the part it is of, and never from before the range', () => {
        const now = T + 10;
        const past = old();
        past.start(now - 1000, 'web', web);
        past.end(now - QUARTER - 1, 'web', web, 'failed');
        past.start(now - 950, 'api', api);
        past.end(now - QUARTER, 'api', api, 'failed');
        const slices = cut(past, { now });
        // Both ends are in the first part, one of them out of the range.
        expect(slices[0]!.failed.map(run => run.workload)).toEqual(['api']);
        expect(slices.flatMap(slice => slice.changed)).toEqual([]);
    });

    it('has the end of now', () => {
        const past = old();
        past.end(T, 'old', web, 'failed');
        expect(cut(past).at(-1)!.failed).toHaveLength(1);
    });

    it('is a change only when it is no failure', () => {
        const report = job('report', { workload_id: 'eeee' });
        const past = log();
        past.start(T - 200, 'web', web);
        for (const at of [T - 180, T - 140, T - 100]) {
            past.end(at, 'web', web, 'failed');
            past.start(at + 10, 'web', web);
        }
        past.start(T - 60, 'report', report);
        past.end(T - 30, 'report', report, 'failed');
        const slices = cut(past);
        expect(slices.flatMap(slice => slice.failed)).toHaveLength(4);
        // As History: the starts between two failures are of the loop, the last is news.
        expect(slices.flatMap(slice => slice.changed).map(row => row.events[0]!.t_wall))
            .toEqual([T - 200, T - 90, T - 60]);
    });
});

describe('the part of a time', () => {
    it('is the one that has it, also when the parts are cut anew', () => {
        const past = log();
        past.start(T - 100, 'web', web);
        const early = cut(past);
        const later = cut(past, { now: T + 100 });
        expect(partAt(early, early[7]!.to)).toBe(7);
        // Twice as long, they hold twice as much.
        expect(partAt(later, early[7]!.to)).toBe(3);
        expect(partAt(later, early[0]!.to)).toBe(0);
        expect(partAt(later, T)).toBe(9);
    });

    it('is none once it is out of the range, or with nothing read', () => {
        const slices = cut(old());
        const later = cut(old(), { now: T + 45 });
        expect(partAt(later, slices[0]!.to - 1)).toBe(-1);
        expect(partAt(slices, null)).toBe(-1);
    });

    it('is the only one there is', () => {
        const slices = cut(log());
        expect(partAt(slices, slices[0]!.to)).toBe(0);
    });
});

describe('a moment', () => {
    const moment = (past: Log, now = T) => momentOf(cut(past, { now }).at(-1)!, now);

    it('says how many agents ran, also with nothing to tell', () => {
        expect(moment(old(), T + 5)).toEqual({ fact: '1 agent at 12:00', note: 'Nothing changed' });
        expect(momentOf(cut(log())[0]!, T)).toEqual({ fact: 'No agents at 12:00', note: 'Nothing changed' });
    });

    it('tells the failures by workload first, and counts what is too much to say', () => {
        const past = old();
        past.start(T - 900, 'web-1', web);
        past.start(T - 900, 'web-2', web);
        past.start(T - 900, 'api', api);
        past.end(T - 1, 'web-1', web, 'failed');
        past.end(T - 1, 'web-2', web, 'failed');
        past.end(T - 1, 'api', api, 'failed');
        past.start(T - 1, 'late', workload('late', { workload_id: 'dddd' }));
        expect(momentOf(cut(past).at(-2)!, T)).toEqual({
            fact: '2 agents at 12:00', note: 'web failed 2 times, api failed and 1 more', tone: 'bad',
        });
    });

    it('says the words of History of what changed', () => {
        const past = old();
        past.start(T + 1, 'web-2', web);
        expect(moment(past, T + 5).note).toBe('web started a replica');
    });

    it('has the date when it is of another day', () => {
        expect(momentOf(cut(old(), { range: DAY })[0]!, T).fact).toBe('1 agent at 22 Dec 13:12');
    });
});

describe('the ceiling', () => {
    const of = (count: number, total: number, before = count) =>
        ceiling([{ key: 0, to: 1, before, count, failed: [], changed: [] }], total);

    it('is the worker slots when half of them were used', () => {
        expect(of(6, 12)).toBe(12);
        expect(of(12, 12)).toBe(12);
        expect(of(13, 12)).toBe(13);
        expect(of(1, 12, 6)).toBe(12);
    });

    it('is just over the most agents when they are few for the slots', () => {
        expect(of(10, 100)).toBeCloseTo(11);
    });

    it('is never nothing', () => {
        expect(of(0, 12)).toBeGreaterThan(0);
        expect(of(0, 0)).toBeGreaterThan(0);
    });
});

describe('the curve', () => {
    it('never goes over or under the two values it joins', () => {
        const points: [number, number][] = [[0, 90], [10, 20], [20, 20], [30, 25], [40, 80]];
        const parts = [...curve(points).matchAll(/C\S+ (\S+) \S+ (\S+) \S+ (\S+)/g)];
        expect(parts).toHaveLength(4);
        parts.forEach((part, i) => {
            const [first, second, end] = part.slice(1).map(Number) as [number, number, number];
            const between = [points[i]![1], end].sort((a, b) => a - b) as [number, number];
            for (const y of [first, second]) {
                expect(y).toBeGreaterThanOrEqual(between[0]);
                expect(y).toBeLessThanOrEqual(between[1]);
            }
        });
    });

    it('of a single point is nothing', () => {
        expect(curve([[0, 5]])).toBe('');
    });
});
