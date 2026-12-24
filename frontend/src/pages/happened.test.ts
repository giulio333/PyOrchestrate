import { describe, expect, test } from 'vitest';
import type { HistoryEvent } from '../api/types';
import {
    about, happened, hasFailed, latest, namesNone, rememberRows, sentence,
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
        [[9, 'collector replaced a replica, now on revision 2']],
        [[9, 'collector replaced 2 replicas, now on revision 2']],
    ]);
});

test('without a revision on both sides the two stay apart', () => {
    expect(sentences([up(1, 0, 2), down(2, 0)]))
        .toEqual(['collector started a replica', 'collector stopped a replica']);
    expect(sentences([down(1, 0, 1), up(2, 0)]))
        .toEqual(['collector stopped a replica', 'collector started a replica']);
    expect(sentences([down(1, 0, 1), down(2, 0), up(3, 0, 2)]))
        .toEqual(['collector stopped 2 replicas', 'collector started a replica']);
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

describe('a scale is not hidden in a rollout', () => {
    /** Of a rollout that begins `at`, each a start and then a stop, or the other way round. */
    const steps = (count: number, at = 0, stopFirst = false): HistoryEvent[] =>
        Array.from({ length: count }, (_, i) => {
            const [seq, t] = [100 * at + 2 * i, at + 3 * i];
            return stopFirst ? [down(seq, t, 1), up(seq + 1, t, 2)]
                : [up(seq, t, 2), down(seq + 1, t, 1)];
        }).flat();
    const many = (count: number, make: (seq: number) => HistoryEvent) =>
        Array.from({ length: count }, (_, i) => make(9000 + i));

    test('up, right after it', () => {
        // The first of the ten may be a step more of it: nobody can tell.
        expect(sentences([...steps(3), ...many(10, seq => up(seq, 8, 2))])).toEqual([
            'collector replaced 3 replicas, now on revision 2', 'collector started 9 replicas']);
    });

    test('up, in the middle of it', () => {
        expect(sentences([...steps(1), ...many(4, seq => up(seq, 1, 2)), ...steps(2, 4, true)]))
            .toEqual(['collector replaced a replica, now on revision 2',
                'collector started 3 replicas',
                'collector replaced 2 replicas, now on revision 2']);
    });

    test('down, right after it', () => {
        expect(sentences([...steps(3), ...many(2, seq => down(seq, 8, 2))])).toEqual([
            'collector replaced 3 replicas, now on revision 2', 'collector stopped 2 replicas']);
    });

    test('down, in the middle of it', () => {
        expect(sentences([...steps(1), ...many(4, seq => down(seq, 1, 1))])).toEqual([
            'collector replaced a replica, now on revision 2', 'collector stopped 3 replicas']);
    });

    test('before it, up or down', () => {
        expect(sentences([...many(3, seq => up(seq, 0, 1)), ...steps(2, 1)])).toEqual([
            'collector started 3 replicas', 'collector replaced 2 replicas, now on revision 2']);
        expect(sentences([...many(3, seq => down(seq, 0, 1)), ...steps(2, 1)])).toEqual([
            'collector stopped 3 replicas', 'collector replaced 2 replicas, now on revision 2']);
    });

    test('made by the change that starts it', () => {
        // From 2 replicas to 5: the new ones come first, and are more than it runs at once.
        expect(sentences([...many(3, seq => up(seq, 0, 2)), ...steps(2, 3, true)])).toEqual([
            'collector started 3 replicas', 'collector replaced 2 replicas, now on revision 2']);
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
