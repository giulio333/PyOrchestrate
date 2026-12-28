import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { joinedCalls, readCalls } from './calls';
import { event, type Fake, fakeFetch, history } from './fake';
import type { HistoryAnswer } from './state';

let fake: Fake;
beforeEach(() => { fake = fakeFetch(); });
afterEach(() => vi.unstubAllGlobals());

const call = (seq: number) => event(seq, { event_name: 'CAPABILITY_INVOKED' });
/** An answer with those calls, of which the orchestrator keeps from `oldest` on. */
const answer = (seqs: number[], oldest = 0, instance?: string) => {
    const reply = history(seqs.map(call), instance ? { instance } : {});
    const body = reply.body as { data: HistoryAnswer };
    body.data.capacity_info.stores.CAPABILITY_INVOKED =
        { capacity: 5, current_size: 5, oldest_seq: oldest };
    return reply;
};
const seqs = (state: { events: { seq: number }[] }) => state.events.map(({ seq }) => seq);

test('asks only for the calls, then only for what is new', async () => {
    fake.history = [answer([3, 7]), answer([9])];
    const first = await readCalls(null);
    const next = await readCalls(first);
    expect(fake.calls.map(({ path }) => path)).toEqual([
        '/api/history?last=1000000&event_type=CAPABILITY_INVOKED',
        '/api/history?last=1000000&event_type=CAPABILITY_INVOKED&after_seq=7',
    ]);
    expect(seqs(next)).toEqual([3, 7, 9]);
});

test('forgets what the orchestrator has forgotten, and keeps the array otherwise', async () => {
    fake.history = [answer([3, 7, 9])];
    const held = await readCalls(null);
    const data = (reply: ReturnType<typeof answer>) => (reply.body as { data: HistoryAnswer }).data;
    expect(seqs(joinedCalls(held, data(answer([12], 7))))).toEqual([7, 9, 12]);
    expect(joinedCalls(held, data(answer([], 3))).events).toBe(held.events);
});

test('starts again with another orchestrator', async () => {
    fake.history = [answer([3, 7]), answer([], 0, 'another'), answer([1], 0, 'another')];
    const next = await readCalls(await readCalls(null));
    expect([next.instance, seqs(next)]).toEqual(['another', [1]]);
});
