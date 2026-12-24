import { expect, test } from 'vitest';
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

test('another workload in between separates', () => {
    expect(sentences([
        start(1, 0, 'collector'), start(2, 0, 'collector'), start(3, 0, 'publisher'),
        start(4, 0, 'collector'),
    ])).toEqual([
        'collector started 2 replicas', 'publisher started a replica',
        'collector started a replica',
    ]);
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
        start(1, 0, 'collector'), start(2, 0, 'collector-b'), start(3, 0, 'collector'),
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

/** Scales, failures, Jobs, quiet events and pauses, as they come. */
function long(count: number): HistoryEvent[] {
    let at = 0;
    return Array.from({ length: count }, (_, i) => {
        at += i % 17 === 0 ? 30 : 1;
        const workload = ['web', 'web', 'web', 'mail'][Math.floor(i / 7) % 4]!;
        if (i % 3 === 0) return ready(i + 1, at);
        if (i % 29 === 0) return end(i + 1, at, workload, 'failed', 'boom');
        return start(i + 1, at, workload, i % 41 === 0 ? 'job' : 'deployment');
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
