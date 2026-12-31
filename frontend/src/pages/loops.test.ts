import { describe, expect, it, test } from 'vitest';
import type { HistoryEvent } from '../api/types';
import { happened, sentence } from './happened';
import { isLoop } from './loops';

/** The events of the replicas of `web`, in the order they are told. */
function log(type = 'deployment', workload_id = 'aaaa') {
    const events: HistoryEvent[] = [];
    const tell = (t_wall: number, event_name: string, agent: string, more = {}) => {
        events.push({
            seq: events.length + 1, t_wall, event_name, agent, severity: 'INFO',
            data: { workload: 'web', workload_type: type, workload_id, ...more },
        });
    };
    return {
        events,
        start: (at: number, agent = 'web-1') => tell(at, 'agent_registered', agent),
        fail: (at: number, agent = 'web-1', reason = 'boom') =>
            tell(at, 'agent_terminated', agent, { outcome: 'failed', reason }),
        /** Runs of 20 s, each after a pause. */
        loop(at: number, pauses: number[], agent = 'web-1') {
            let now = at;
            for (const pause of pauses) {
                this.start(now + pause, agent);
                now += pause + 20;
                this.fail(now, agent);
            }
            return now;
        },
    };
}

const told = (events: HistoryEvent[]) => happened(events).map(sentence);
const seqs = (events: HistoryEvent[]) => happened(events).map(row => row.events.map(({ seq }) => seq));

describe('a Deployment that keeps failing', () => {
    it('is one row, with the starts between its failures', () => {
        const past = log();
        past.loop(1000, [0, 10, 20]);
        expect(told(past.events)).toEqual([
            'web started a replica', expect.stringMatching(/^web failed 3 times since .*, boom$/),
        ]);
        // The first start is news of its own.
        expect(seqs(past.events)).toEqual([[1], [2, 3, 4, 5, 6]]);
        expect(happened(past.events).map(isLoop)).toEqual([false, true]);
    });

    it('is placed by its last failure, and keeps the number of its first', () => {
        const past = log();
        past.loop(1000, [0, 10]);
        expect(happened(past.events)[1]).toMatchObject({ seq: 2, place: 4 });
        past.loop(1050, [10]);
        expect(happened(past.events)[1]).toMatchObject({ seq: 2, place: 6 });
    });

    it('is one row for all of its replicas', () => {
        const past = log();
        past.start(1000, 'web-1');
        past.start(1000, 'web-2');
        past.fail(1020, 'web-1');
        past.fail(1021, 'web-2');
        past.start(1030, 'web-1');
        past.fail(1050, 'web-1');
        expect(told(past.events)).toEqual(['web started 2 replicas', 'web failed 3 times, boom']);
    });

    it('goes on through the longest pause before a retry', () => {
        const past = log();
        past.loop(1000, [0, 299, 299]);
        expect(told(past.events).at(-1)).toMatch(/^web failed 3 times since /);
    });
});

describe('another row begins', () => {
    const last = (events: HistoryEvent[]) => told(events).slice(-1);

    it('after a run that lasted enough to close the failure', () => {
        const past = log();
        const end = past.loop(1000, [0, 1]);
        past.start(end + 1);
        past.fail(end + 301);
        expect(last(past.events)).toEqual(['web failed, boom']);
    });

    it('when the reason is another one', () => {
        const past = log();
        const end = past.loop(1000, [0, 1]);
        past.start(end + 1);
        past.fail(end + 10, 'web-1', 'bang');
        expect(told(past.events)).toEqual([
            'web started a replica', 'web failed 2 times, boom', 'web started a replica',
            'web failed, bang',
        ]);
    });

    it('when a workload of the same name takes its place', () => {
        const [before, after] = [log(), log('deployment', 'bbbb')];
        const end = before.loop(1000, [0, 1]);
        after.loop(end + 5, [0]);
        const events = [...before.events, ...after.events].map((item, i) => ({ ...item, seq: i + 1 }));
        expect(last(events)).toEqual(['web failed, boom']);
    });
});

test('each attempt of a Job stays a row', () => {
    const past = log('job');
    past.loop(1000, [0, 10]);
    expect(happened(past.events).some(isLoop)).toBe(false);
    expect(told(past.events)).toHaveLength(4);
});

test('no event is lost, and none is told twice', () => {
    const past = log();
    past.loop(1000, [0, 10, 20], 'web-1');
    past.loop(1100, [0, 5], 'web-2');
    past.start(1300, 'web-3');
    expect(seqs(past.events).flat().sort((a, b) => a - b))
        .toEqual(past.events.map(item => item.seq));
});
