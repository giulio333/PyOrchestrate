import { expect, test } from 'vitest';
import type { HistoryEvent } from '../api/types';
import { matching, older, shownFrom, typeCounts } from './shownEvents';

function told(seq: number, event_name: string, agent: string | null): HistoryEvent {
    return { seq, t_wall: seq, event_name, agent, severity: 'INFO', data: {} };
}

const EVENTS = [
    told(1, 'INIT', null),
    told(2, 'agent_ready', 'Collector'),
    told(3, 'agent_started', 'collector-ab12'),
    told(4, 'agent_ready', 'publisher'),
];
const seqs = (events: HistoryEvent[]) => events.map(item => item.seq);

test('matches any part of the agent name, whatever the case, and the whole type', () => {
    expect(matching(EVENTS, '', null)).toBe(EVENTS);
    expect(seqs(matching(EVENTS, 'LECTOR', null))).toEqual([2, 3]);
    expect(seqs(matching(EVENTS, '', 'agent_ready'))).toEqual([2, 4]);
    expect(seqs(matching(EVENTS, 'collector', 'agent_ready'))).toEqual([2]);
    expect(matching(EVENTS, '', 'agent')).toEqual([]);
});

test('matches whole, case included, what is between double quotes', () => {
    expect(seqs(matching(EVENTS, '"collector-ab12"', null))).toEqual([3]);
    expect(seqs(matching(EVENTS, '"Collector"', null))).toEqual([2]);
    expect(matching(EVENTS, '"collector"', null)).toEqual([]);
    // Not between quotes: any part, the quote included.
    expect(matching(EVENTS, '"', null)).toEqual([]);
    expect(matching(EVENTS, '"Collector', null)).toEqual([]);
});

test('finds a call by its replica and by who made it', () => {
    const call = { ...told(5, 'CAPABILITY_INVOKED', 'orders-1'), data: { caller: 'customer' } };
    const refused = { ...told(6, 'CAPABILITY_INVOKED', null), data: { source: 'cli' } };
    const calls = [call, refused];
    expect(matching(calls, 'CUSTOM', null)).toEqual([call]);
    expect(matching(calls, '"orders-1"', null)).toEqual([call]);
    expect(matching(calls, 'cli', null)).toEqual([]);
    // Another event may have such a word in its data.
    expect(matching([{ ...EVENTS[0]!, data: { caller: 'customer' } }], 'custom', null)).toEqual([]);
});

test('counts the calls that are kept apart, if there are any', () => {
    expect(typeCounts(EVENTS.slice(0, 1), null, 7)).toEqual([['CAPABILITY_INVOKED', 7], ['INIT', 1]]);
    expect(typeCounts(EVENTS.slice(0, 1), null, 0)).toEqual([['INIT', 1]]);
});

test('counts the types in alphabetical order, the chosen one also when it has none', () => {
    expect(typeCounts(EVENTS, null)).toEqual(
        [['agent_ready', 2], ['agent_started', 1], ['INIT', 1]]);
    expect(typeCounts(EVENTS.slice(0, 1), 'agent_gone')).toEqual([['agent_gone', 0], ['INIT', 1]]);
});

test('keeps what was shown when newer events arrive, and goes back 200 at a time', () => {
    const many = Array.from({ length: 450 }, (_, i) => told(i + 1, 'agent_ready', null));
    expect(shownFrom(many, null)).toBe(250);
    expect(shownFrom(many.slice(0, 3), null)).toBe(0);
    const from = many[250]!.seq;
    expect(shownFrom([...many, told(451, 'agent_ready', null)], from)).toBe(250);
    // Forgotten since: the next one takes its place.
    expect(shownFrom(many.filter(item => item.seq !== from), from)).toBe(250);
    expect(older(many, 250)).toBe(51);
    expect(older(many, 50)).toBe(1);
});
