import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { type Fake, fakeFetch, line, lines, logs } from './fake';
import {
    type Item, joined, type LogFilters, type LogsState, logsPath, MAX_LINES, newSince, readLogs,
} from './logs';

const ANY: LogFilters = { workload: '', agent: '', level: '', text: '' };
const first = (...answer: Parameters<typeof logs>) => joined(null, logs(...answer), ANY);

/** `3` for a line, `skipped 5` for a gap, with the agent it is of. */
const told = (state: LogsState) => state.items.map((item: Item) => (item.kind === 'line'
    ? item.line.seq : [item.why, item.count, item.agent].filter(Boolean).join(' ')));

test('the first reading is of what is kept, and says so when there was more', () => {
    const state = first(lines(1, 3));
    expect(told(state)).toEqual([1, 2, 3]);
    expect(state).toMatchObject({ arrived: 3, restarted: false, earlier: false });
    expect(state.last).toMatchObject({ last_seq: 3, count: 3, level: 'DEBUG' });
    // Left out by the limit of an answer: there were more, and no hole in these.
    const limited = first(lines(2001, 3000), { skipped: 1000 });
    expect(told(limited)[0]).toBe(2001);
    expect(limited.earlier).toBe(true);
});

test.each([
    [ANY, { count: 4 }, true],
    [ANY, { count: 3 }, false],
    [{ ...ANY, level: 'error' }, { count: 90, errors: 4 }, true],
    [{ ...ANY, level: 'error' }, { count: 90, errors: 3, warnings: 9 }, false],
    [{ ...ANY, level: 'warning' }, { count: 90, errors: 1, warnings: 3 }, true],
    [{ ...ANY, level: 'warning' }, { count: 90, errors: 1, warnings: 2 }, false],
    // The counts do not tell how many of the others match.
    [{ ...ANY, level: 'info' }, { count: 90 }, false],
    [{ ...ANY, text: 'read' }, { count: 90 }, false],
    [{ ...ANY, level: 'error', text: 'read' }, { count: 90, errors: 90 }, false],
] as const)('there are earlier lines only where it is known: %j %j', (filters, counts, earlier) => {
    expect(joined(null, logs(lines(1, 3), counts), filters).earlier).toBe(earlier);
});

test('what comes later is added, and what was skipped stands before it', () => {
    const before = first(lines(1, 3));
    const next = joined(before, logs(lines(4, 5)), ANY);
    expect(told(next)).toEqual([1, 2, 3, 4, 5]);
    expect(next.arrived).toBe(5);
    const behind = joined(next, logs(lines(16, 17), { skipped: 10 }), ANY);
    expect(told(behind)).toEqual([1, 2, 3, 4, 5, 'skipped 10', 16, 17]);
    expect(behind.earlier).toBe(false);
});

test('without anything new the items are the same, for the list is not drawn again', () => {
    const before = first(lines(1, 3));
    const next = joined(before, logs([], { last_seq: 3, count: 3 }), ANY);
    expect(next.items).toBe(before.items);
});

test('the lines an agent lost stand where they are missing, with its name', () => {
    const next = joined(first(lines(1, 2)), logs(
        [line(3), line(4, { agent: 'sensors-1', not_received: 340 })], { not_received: 340 }), ANY);
    expect(told(next)).toEqual([1, 2, 3, 'not received 340 sensors-1', 4]);
});

test('those told by a line that is not shown stand before what is new', () => {
    const before = first(lines(1, 2), { not_received: 7 });
    // On the first reading, on top: nobody knows where.
    expect(told(before)).toEqual(['not received 7', 1, 2]);
    const next = joined(before, logs(
        [line(5, { agent: 'a', not_received: 2 })], { not_received: 12 }), ANY);
    expect(told(next)).toEqual(['not received 7', 1, 2, 'not received 3', 'not received 2 a', 5]);
    // With one agent asked for, they are its own.
    const own = joined(null, logs(lines(1, 1), { not_received: 7 }), { ...ANY, agent: 'a' });
    expect(told(own)).toEqual(['not received 7 a', 1]);
});

test('an agent that left the memory and came back starts its totals again', () => {
    const before = first(lines(1, 2), { count: 500, not_received: 40 });
    const gone = joined(before, logs([], { last_seq: 9, count: 0, not_received: 0 }), ANY);
    expect(told(gone)).toEqual(['not received 40', 1, 2]);
    const back = joined(gone, logs([line(10)], { count: 1, not_received: 3 }), ANY);
    expect(told(back)).toEqual(['not received 40', 1, 2, 'not received 3', 10]);
});

test('holes of one kind with no line between are one, which grows', () => {
    const filters = { ...ANY, level: 'error' } as const;
    let state = joined(null, logs([line(1)], { errors: 1 }), filters);
    for (const seq of [3000, 6000, 9000]) {
        state = joined(state, logs(
            [], { last_seq: seq, count: seq, skipped: 2000, not_received: seq / 100 }), filters);
    }
    expect(told(state)).toEqual([1, 'skipped 6000', 'not received 90']);
    const id = state.items[1]!.id;
    state = joined(state, logs([line(9001)], { not_received: 90, skipped: 1 }), filters);
    expect(told(state)).toEqual([1, 'skipped 6001', 'not received 90', 9001]);
    expect(state.items[1]!.id).toBe(id);
    expect(new Set(state.items.map(item => item.id)).size).toBe(state.items.length);
});

test('beyond the most a page holds the oldest go, with the holes before them', () => {
    let state = first([line(1), line(2, { not_received: 5 })], { not_received: 5 });
    expect(state.earlier).toBe(false);
    for (let from = 3; from <= MAX_LINES + 1; from += 1000) {
        const to = Math.min(from + 999, MAX_LINES + 1);
        state = joined(state, logs(lines(from, to), { not_received: 5 }), ANY);
    }
    expect(told(state).slice(0, 2)).toEqual([2, 3]);
    expect(state.items).toHaveLength(MAX_LINES);
    expect(state).toMatchObject({ earlier: true, arrived: MAX_LINES + 1 });
});

test('the new lines of a page held still are counted, those that went too', () => {
    const held = first(lines(1, 3));
    const now = joined(held, logs(lines(4, 9)), ANY);
    expect(newSince(held, now)).toBe(6);
    expect(newSince(held, held)).toBe(0);
    // Another orchestrator: all of its lines are new.
    const other = first(lines(1, 2), { instance: 'another' });
    expect(newSince(held, other)).toBe(2);
});

test('a reading knows its filters, one object from its start to its end', () => {
    const filters = { ...ANY, level: 'error' } as const;
    const start = joined(null, logs([line(1)]), filters);
    expect(start.filters).toEqual(filters);
    // Another object with the same choice, as each drawing of the page may give.
    expect(joined(start, logs([line(2)]), { ...filters }).filters).toBe(start.filters);
    // The same choice made again is another reading.
    expect(joined(null, logs([line(1)]), filters).filters).not.toBe(start.filters);
});

test('the address asks for what is chosen, and goes on from the reading before', () => {
    const query = (path: string) => Object.fromEntries(new URL(path, 'http://x').searchParams);
    expect(logsPath(ANY, null)).toBe('/api/logs');
    expect(query(logsPath({ workload: 'a/b&c', agent: 'a%2Fb', level: 'warning', text: '100% <b>' },
        null))).toEqual({ workload: 'a/b&c', agent: 'a%2Fb', min_level: 'WARNING', text: '100% <b>' });
    expect(query(logsPath({ ...ANY, level: 'info' }, null))).toEqual({ min_level: 'INFO' });
    expect(query(logsPath({ ...ANY, level: 'error' }, first(lines(1, 3), { count: 2 }))))
        .toEqual({ min_level: 'ERROR', after_seq: '3', after_count: '2' });
});

let fake: Fake;
beforeEach(() => { fake = fakeFetch(); });
afterEach(() => { vi.unstubAllGlobals(); });
const { signal } = new AbortController();
const reply = (...answer: Parameters<typeof logs>) => ({ status: 200, body: logs(...answer) });

test('another orchestrator is read from the start, and the page says it was restarted', async () => {
    fake.logs = [
        reply(lines(1, 9)), reply([], { instance: 'another', last_seq: 4 }),
        reply(lines(1, 4), { instance: 'another' }), reply([line(5)], { instance: 'another' }),
    ];
    const before = await readLogs(null, ANY, signal);
    expect(before).toMatchObject({ restarted: false });
    const after = await readLogs(before, ANY, signal);
    expect(fake.calls.map(call => call.path)).toEqual([
        '/api/logs', '/api/logs?after_seq=9&after_count=9', '/api/logs']);
    expect(told(after)).toEqual([1, 2, 3, 4]);
    expect(after).toMatchObject({ restarted: true, arrived: 4 });
    // It goes on being the same reading, which may be held still.
    expect(after.filters).toBe(before.filters);
    // It goes on saying so.
    expect(await readLogs(after, ANY, signal)).toMatchObject({ restarted: true, arrived: 5 });
});
