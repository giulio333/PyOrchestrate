import { describe, expect, test } from 'vitest';
import type { HistoryEvent } from '../api/types';
import {
    about, happened, hasFailed, latest, namesNone, rememberRows, type Row, sentence,
} from './happened';

type Data = Record<string, string>;

/** An event `at` seconds from the first. */
function told(seq: number, at: number, event_name: string, data: Data): HistoryEvent {
    return { seq, t_wall: 1000 + at, event_name, agent: `a-${seq}`, severity: 'INFO', data };
}

const start = (seq: number, at: number, workload: string, workload_type = 'deployment') =>
    told(seq, at, 'agent_registered', { workload, workload_type });
const end = (seq: number, at: number, workload: string, outcome: string, reason = '') =>
    told(seq, at, 'agent_terminated', { workload, workload_type: 'deployment', outcome, reason });
const ready = (seq: number, at: number) => told(seq, at, 'agent_ready', {});

const sentences = (events: HistoryEvent[]) => happened(events).map(sentence);

const on = (revision: number | undefined, item: HistoryEvent): HistoryEvent => ({
    ...item,
    data: { ...item.data, ...(revision !== undefined && { revision: String(revision) }) },
});
const up = (seq: number, at: number, revision?: number, workload = 'collector') =>
    on(revision, start(seq, at, workload));
const down = (seq: number, at: number, revision?: number, workload = 'collector') =>
    on(revision, end(seq, at, workload, 'cancelled'));

test('a scale of five is one row, which keeps its events', () => {
    const events = [0, 1, 2, 3, 4].map(i => end(i + 7, i, 'collector', 'cancelled'));
    const rows = happened(events);
    expect(rows).toEqual([{ seq: 7, events }]);
    expect(sentence(rows[0]!)).toBe('collector stopped 5 replicas');
});

test('starts and stops are told apart, and one alone is a replica', () => {
    expect(sentences([
        start(1, 0, 'collector'), start(2, 0, 'collector'), end(3, 1, 'collector', 'cancelled'),
    ])).toEqual(['collector started 2 replicas', 'collector stopped a replica']);
});

test('what has no sentence is left out, and separates nothing', () => {
    expect(sentences([
        told(1, 0, 'INIT', {}), start(2, 0, 'collector'), ready(3, 0), start(4, 1, 'collector'),
        ready(5, 1),
    ])).toEqual(['collector started 2 replicas']);
    expect(happened([ready(1, 0)])).toEqual([]);
});

test('another workload in between separates nothing, whatever happens to it', () => {
    const events = [
        start(1, 0, 'collector'), start(2, 0, 'collector'), start(3, 0, 'publisher'),
        end(4, 0, 'publisher', 'failed', 'boom'), start(5, 0, 'cleanup', 'job'),
        start(6, 0, 'collector'),
    ];
    expect(sentences(events)).toEqual([
        'collector started 3 replicas', 'publisher started a replica',
        'publisher failed, boom', 'cleanup started',
    ]);
    // Each in the place of its first event.
    expect(happened(events).map(row => row.seq)).toEqual([1, 3, 4, 5]);
});

test('five seconds from the one before join, six do not', () => {
    expect(sentences([0, 5, 10, 16].map((at, i) => start(i + 1, at, 'collector'))))
        .toEqual(['collector started 3 replicas', 'collector started a replica']);
});

test('a failure separates, and is never joined', () => {
    const events = [
        end(1, 0, 'collector', 'cancelled'), end(2, 0, 'collector', 'failed', 'boom'),
        end(3, 0, 'collector', 'failed', 'boom'), end(4, 0, 'collector', 'cancelled'),
    ];
    expect(sentences(events)).toEqual([
        'collector stopped a replica', 'collector failed, boom', 'collector failed, boom',
        'collector stopped a replica',
    ]);
    expect(events.map(hasFailed)).toEqual([false, true, true, false]);
});

test('a run that ended by itself is not one that was stopped', () => {
    expect(sentences([
        end(1, 0, 'collector', 'cancelled'), end(2, 0, 'collector', 'succeeded'),
        end(3, 0, 'collector', 'cancelled'), end(4, 0, 'collector', 'cancelled'),
    ])).toEqual(['collector stopped a replica', 'collector stopped a replica',
        'collector stopped 2 replicas']);
    expect(sentences([up(1, 0, 2), down(2, 0, 1), on(1, end(3, 0, 'collector', 'succeeded')),
        up(4, 0, 2), down(5, 0, 1)])).toEqual([
        'collector replaced a replica, now on revision 2', 'collector stopped a replica',
        'collector replaced a replica, now on revision 2']);
});

test('a Job is never joined', () => {
    expect(sentences([start(1, 0, 'cleanup', 'job'), start(2, 0, 'cleanup', 'job')]))
        .toEqual(['cleanup started', 'cleanup started']);
});

test('an event that joins leaves its row the same one', () => {
    const events = [start(1, 0, 'publisher'), start(2, 1, 'collector')];
    const seqs = (more: HistoryEvent[]) => happened([...events, ...more]).map(row => row.seq);
    expect(seqs([start(3, 4, 'collector')])).toEqual([1, 2]);
    expect(seqs([start(3, 40, 'collector')])).toEqual([1, 2, 3]);
});

test('finds by the name of the workload, whole between quotes, and joins no more', () => {
    const rows = happened([
        start(1, 0, 'collector'), start(2, 0, 'collector-b'), start(3, 40, 'collector'),
    ]);
    const seqs = (text: string) => about(rows, text).map(row => row.seq);
    expect(about(rows, '')).toBe(rows);
    expect(seqs('LECTOR')).toEqual([1, 2, 3]);
    expect(seqs('"collector"')).toEqual([1, 3]);
    expect(seqs('a-1')).toEqual([]);
});

test('a name between quotes that no workload has is not one to keep', () => {
    const names = ['collector', 'web'];
    expect(namesNone('"collector-9a16"', names)).toBe(true);
    expect(namesNone('"Web"', names)).toBe(true);
    expect(namesNone('"web"', names)).toBe(false);
    // Without quotes it is a part that is being typed.
    expect(namesNone('nobody', names)).toBe(false);
    expect(namesNone('"', names)).toBe(false);
    expect(namesNone('', names)).toBe(false);
});

test('the rows are the same ones while the events that have a sentence are', () => {
    const rowsOf = rememberRows();
    const events = [start(1, 0, 'web'), ready(2, 1)];
    const rows = rowsOf(events);
    expect(rows).toEqual(happened(events));
    expect(rowsOf([...events, ready(3, 2)])).toBe(rows);
    // One forgotten that had no sentence changes nothing either.
    expect(rowsOf([events[0]!])).toBe(rows);
    const more = [...events, start(4, 3, 'web')];
    expect(rowsOf(more)).not.toBe(rows);
    expect(rowsOf(more)).toEqual(happened(more));
});

test('a rollout is one row, whichever of the two comes first', () => {
    const startFirst = [up(1, 0, 2), down(2, 0, 1), up(3, 3, 2), down(4, 3, 1), up(5, 6, 2),
        down(6, 6, 1)];
    expect(happened(startFirst)).toEqual([{ seq: 1, events: startFirst }]);
    expect(sentences(startFirst)).toEqual(['collector replaced 3 replicas, now on revision 2']);
    const stopFirst = [down(1, 0, 1), up(2, 0, 2), down(3, 3, 1), up(4, 3, 2)];
    expect(sentences(stopFirst)).toEqual(['collector replaced 2 replicas, now on revision 2']);
});

test('the number of a rollout grows, and the row stays the same one', () => {
    const events = [up(9, 0, 2), down(10, 0, 1), up(11, 3, 2), down(12, 3, 1)];
    const told = [1, 2, 3, 4].map(length => happened(events.slice(0, length)));
    expect(told.map(rows => rows.map(row => [row.seq, sentence(row)]))).toEqual([
        [[9, 'collector started a replica']],
        [[9, 'collector replaced a replica, now on revision 2']],
        // Of a scale, for all one can tell before the stop comes.
        [[9, 'collector replaced a replica, now on revision 2'],
            [11, 'collector started a replica']],
        [[9, 'collector replaced 2 replicas, now on revision 2']],
    ]);
});

test('without a revision on both sides the two stay apart', () => {
    expect(sentences([up(1, 0, 2), down(2, 0)]))
        .toEqual(['collector started a replica', 'collector stopped a replica']);
    expect(sentences([down(1, 0, 1), up(2, 0)]))
        .toEqual(['collector stopped a replica', 'collector started a replica']);
    // One of the two is of an older revision, the other of nobody knows which.
    expect(sentences([down(1, 0, 1), down(2, 0), up(3, 0, 2)])).toEqual([
        'collector replaced a replica, now on revision 2', 'collector stopped a replica']);
});

test('only starts of a newer revision replace, and only what was stopped', () => {
    expect(sentences([up(1, 0, 2), down(2, 0, 2)]))
        .toEqual(['collector started a replica', 'collector stopped a replica']);
    expect(sentences([down(1, 0, 3), up(2, 0, 2)]))
        .toEqual(['collector stopped a replica', 'collector started a replica']);
    expect(sentences([up(1, 0, 2), on(1, end(2, 0, 'collector', 'succeeded'))]))
        .toEqual(['collector started a replica', 'collector stopped a replica']);
    // Numbers, not words: 10 comes after 9.
    expect(sentences([down(1, 0, 9), up(2, 0, 10)]))
        .toEqual(['collector replaced a replica, now on revision 10']);
});

test('a rollout does not take in a failure, another workload, a Job or a pause', () => {
    const half = 'collector replaced a replica, now on revision 2';
    const failed = on(1, end(3, 1, 'collector', 'failed', 'boom'));
    expect(sentences([up(1, 0, 2), down(2, 0, 1), failed, up(4, 2, 2), down(5, 2, 1)]))
        .toEqual([half, 'collector failed, boom', half]);
    expect(sentences([up(1, 0, 2), down(2, 0, 1, 'web')]))
        .toEqual(['collector started a replica', 'web stopped a replica']);
    expect(sentences([up(1, 0, 2), down(2, 0, 1), up(3, 61, 2), down(4, 61, 1)]))
        .toEqual([half, half]);
    expect(sentences([
        on(2, start(1, 0, 'cleanup', 'job')), on(1, end(2, 0, 'cleanup', 'cancelled')),
    ])).toEqual(['cleanup started', 'cleanup stopped a replica']);
});

test('a rollout after a rollout is a row of its own', () => {
    expect(sentences([up(1, 0, 2), down(2, 0, 1), up(3, 2, 3), down(4, 2, 2)])).toEqual([
        'collector replaced a replica, now on revision 2',
        'collector replaced a replica, now on revision 3',
    ]);
});

test('starts of two revisions are not one row', () => {
    expect(sentences([up(1, 0, 1), up(2, 1, 1), up(3, 2, 2), down(4, 2, 1)])).toEqual([
        'collector started 2 replicas', 'collector replaced a replica, now on revision 2',
    ]);
});

test('rollouts that go on together are a row each', () => {
    // As two Deployments that read one ConfigMap do, a step every few seconds.
    const steps = [0, 3, 6].flatMap((at, i) => [
        up(4 * i + 1, at, 2, 'alpha'), down(4 * i + 2, at, 1, 'alpha'),
        up(4 * i + 3, at + 1, 5, 'beta'), down(4 * i + 4, at + 1, 4, 'beta'),
    ]);
    expect(sentences(steps)).toEqual([
        'alpha replaced 3 replicas, now on revision 2',
        'beta replaced 3 replicas, now on revision 5',
    ]);
    expect(happened(steps).map(row => row.seq)).toEqual([1, 3]);
});

test('another Deployment that took the name is another', () => {
    const of = (id: string, item: HistoryEvent): HistoryEvent =>
        ({ ...item, data: { ...item.data, workload_id: id } });
    expect(sentences([of('one', down(1, 0, 1)), of('two', up(2, 1, 2))]))
        .toEqual(['collector stopped a replica', 'collector started a replica']);
    // An identifier may be cut, or not be there.
    expect(sentences([of('one...', down(1, 0, 1)), of('one-long', up(2, 1, 2))]))
        .toEqual(['collector replaced a replica, now on revision 2']);
    expect(sentences([down(1, 0, 1), of('two', up(2, 1, 2))]))
        .toEqual(['collector replaced a replica, now on revision 2']);
});

test('the steps of a rollout may be a minute apart, a scale not', () => {
    const slow = [up(1, 0, 2), down(2, 60, 1), up(3, 60, 2), down(4, 120, 1)];
    expect(sentences(slow)).toEqual(['collector replaced 2 replicas, now on revision 2']);
    expect(sentences([down(1, 0, 1), up(2, 60, 2)]))
        .toEqual(['collector replaced a replica, now on revision 2']);
    expect(sentences([up(1, 0, 2), down(2, 61, 1)]))
        .toEqual(['collector started a replica', 'collector stopped a replica']);
    expect(sentences([up(1, 0, 2), up(2, 6, 2), down(3, 40, 2), down(4, 46, 2)])).toEqual([
        'collector started a replica', 'collector started a replica',
        'collector stopped a replica', 'collector stopped a replica',
    ]);
});

describe('a scale and a rollout that come together', () => {
    /** The events one after the other, as they were recorded. */
    const numbered = (events: HistoryEvent[]) => events.map((item, i) => ({ ...item, seq: i + 1 }));
    const told = (...events: HistoryEvent[][]) => sentences(numbered(events.flat()));
    const replacedBy = (count: number) =>
        `collector replaced ${count === 1 ? 'a replica' : `${count} replicas`}, now on revision 2`;
    const started = (count: number) =>
        `collector started ${count === 1 ? 'a replica' : `${count} replicas`}`;
    const stopped = (count: number) =>
        `collector stopped ${count === 1 ? 'a replica' : `${count} replicas`}`;
    const ups = (count: number, at: number, revision = 2) =>
        Array.from({ length: count }, () => up(0, at, revision));
    const downs = (count: number, at: number, revision = 1) =>
        Array.from({ length: count }, () => down(0, at, revision));
    /** A rollout that begins `at`: each start just before the stop it causes. */
    const steps = (count: number, at: number) => Array.from({ length: count }, (_, i) =>
        [...ups(1, at + 3 * i), ...downs(1, at + 3 * i)]).flat();
    /** Without a free slot, each stop makes room for a start. */
    const stopFirst = (count: number, at: number) => Array.from({ length: count }, (_, i) =>
        [...downs(1, at + 3 * i), ...ups(1, at + 3 * i)]).flat();

    // One change raises the replicas and moves them: the new ones come first.
    test.each([[1, 2], [1, 3], [2, 5]])('raised from %i to %i by the change itself', (from, to) => {
        const both = [started(to - from), replacedBy(from)];
        expect(told(ups(to - from, 0), steps(from, 3))).toEqual(both);
        expect(told(ups(to - from, 0), stopFirst(from, 3))).toEqual(both);
    });

    test('lowered by the change itself', () => {
        expect(told(downs(2, 0), steps(3, 0))).toEqual([stopped(2), replacedBy(3)]);
    });

    test('replicas that are not ready are replaced at once', () => {
        expect(told(ups(3, 0), downs(3, 1))).toEqual([replacedBy(3)]);
        expect(told(downs(3, 0), ups(3, 1))).toEqual([replacedBy(3)]);
        expect(told(downs(1, 0), ups(3, 0), downs(2, 1))).toEqual([replacedBy(3)]);
    });

    test('a stop that takes longer than the next step waits is still of its own start', () => {
        const slow = [0, 8, 16].flatMap(at => [...ups(1, at), ...downs(1, at + 5)]);
        expect(told(slow)).toEqual([replacedBy(3)]);
        expect(told(ups(1, 0), slow.slice(2))).toEqual([started(1), replacedBy(2)]);
    });

    test('a scale up before, during and after', () => {
        expect(told(ups(3, 0, 1), steps(2, 1))).toEqual([started(3), replacedBy(2)]);
        expect(told(steps(1, 0), ups(4, 1), steps(2, 4)))
            .toEqual([replacedBy(3), started(4)]);
        expect(told(steps(1, 0), ups(10, 1))).toEqual([replacedBy(1), started(10)]);
        expect(told(stopFirst(2, 0), ups(1, 4))).toEqual([replacedBy(2), started(1)]);
    });

    test('a scale down before, during and after', () => {
        expect(told(downs(1, 0), steps(2, 0))).toEqual([stopped(1), replacedBy(2)]);
        expect(told(downs(1, 0), steps(2, 40))).toEqual([stopped(1), replacedBy(2)]);
        expect(told(steps(1, 0), downs(2, 1), steps(1, 4)))
            .toEqual([replacedBy(2), stopped(2)]);
        // The newest go first, which are of the new revision.
        expect(told(steps(2, 0), downs(2, 4, 2))).toEqual([replacedBy(2), stopped(2)]);
    });

    test('a failure in the middle ends the row, and what starts again is a start', () => {
        const failed = on(2, end(0, 4, 'collector', 'failed', 'boom'));
        expect(told(steps(2, 0), [failed], ups(1, 5), steps(1, 8))).toEqual([
            replacedBy(2), 'collector failed, boom', started(1), replacedBy(1)]);
    });

    test('a start already told leaves its row for the stop it causes', () => {
        const events = numbered([...ups(4, 0), ...downs(1, 3)]);
        const rows = (length: number) => happened(events.slice(0, length))
            .map(row => [row.seq, sentence(row)]);
        expect(rows(4)).toEqual([[1, started(4)]]);
        expect(rows(5)).toEqual([[1, started(3)], [4, replacedBy(1)]]);
    });

    test('whatever comes, the numbers add up', () => {
        const events = long(3000);
        const count = (rows: Row[], what: RegExp) => rows.reduce((sum, row) => {
            const [, many] = what.exec(sentence(row)) ?? [];
            return sum + (many ? Number(many.replace(/^a .*/, '1').replace(/ .*/, '')) : 0);
        }, 0);
        const rows = happened(events).filter(({ events: [first] }) =>
            first!.data.workload_type === 'deployment');
        const of = (name: string) => events.filter(({ event_name, data }) =>
            event_name === name && data.workload_type === 'deployment'
            && data.outcome !== 'failed').length;
        const pairs = count(rows, /replaced (.+), now/);
        expect(pairs).toBeGreaterThan(100);
        expect(pairs + count(rows, /started (.+)/)).toBe(of('agent_registered'));
        expect(pairs + count(rows, /stopped (.+)/)).toBe(of('agent_terminated'));
    });
});

/** Scales, rollouts, failures, Jobs, quiet events and pauses, of several workloads at once. */
function long(count: number): HistoryEvent[] {
    let at = 0;
    return Array.from({ length: count }, (_, i) => {
        at += i % 97 === 0 ? 61 : i % 17 === 0 ? 30 : i % 5 === 0 ? 3 : 1;
        const workload = ['web', 'mail', 'web', 'db'][(i + Math.floor(i / 7)) % 4]!;
        if (i % 3 === 0) return ready(i + 1, at);
        if (i % 29 === 0) return end(i + 1, at, workload, 'failed', 'boom');
        const revision = Math.floor(i / 11) % 3 + 1;
        if (i % 5 === 0) return on(revision - 1, end(i + 1, at, workload, 'cancelled'));
        return on(revision, start(i + 1, at, workload, i % 41 === 0 ? 'job' : 'deployment'));
    });
}

test('the latest rows are the last of all of them', () => {
    const events = long(3000);
    for (const length of [0, 1, 2, 9, 40, 3000]) {
        for (const count of [1, 6]) {
            const part = events.slice(0, length);
            expect(latest(part, count)).toEqual(happened(part).slice(-count));
        }
    }
});

test('reads no further back than the latest rows take', () => {
    const events = long(3000);
    let oldest = events.length;
    const watched = new Proxy(events, {
        get(target, key) {
            if (typeof key === 'string' && /^\d+$/.test(key)) {
                oldest = Math.min(oldest, Number(key));
            }
            return Reflect.get(target, key) as unknown;
        },
    });
    latest(watched, 6);
    expect(oldest).toBeGreaterThan(2900);
});
