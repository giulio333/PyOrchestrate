import { afterEach, expect, test, vi } from 'vitest';
import type { HistoryEvent } from '../api/types';
import type { Run } from '../timeline/runs';
import { clock, day, duration, event, recorded, time } from './format';

afterEach(() => vi.unstubAllEnvs());

const utc = (text: string) => Date.parse(`${text}Z`) / 1000;

test.each([
    ['UTC', '14:09', '22 Dec 23:05'],
    ['Asia/Kolkata', '19:39', '04:35'],
])('writes the time of %s, with the day when it is another one', (zone, today, before) => {
    vi.stubEnv('TZ', zone);
    const now = utc('2026-12-23T15:00:00');
    expect(time(utc('2026-12-23T14:09:40'), now)).toBe(today);
    expect(time(utc('2026-12-22T23:05:00'), now)).toBe(before);
});

test('takes the date of the browser when now is not given', () => {
    vi.stubEnv('TZ', 'UTC');
    vi.useFakeTimers({ now: Date.parse('2026-12-23T15:00:00Z') });
    expect(time(utc('2026-12-23T00:00:00'))).toBe('00:00');
    expect(time(utc('2026-01-02T03:04:00'))).toBe('2 Jan 03:04');
    vi.useRealTimers();
});

test('writes the time alone, with seconds if asked', () => {
    vi.stubEnv('TZ', 'UTC');
    expect(clock(utc('2026-12-22T04:05:09'))).toBe('04:05');
    expect(clock(utc('2026-12-22T04:05:09'), true)).toBe('04:05:09');
});

test.each([
    ['UTC', 'Today', 'Yesterday', '22 December'],
    ['Asia/Kolkata', 'Today', 'Today', 'Yesterday'],
])('names the days of the calendar of %s', (zone, now, late, before) => {
    vi.stubEnv('TZ', zone);
    const today = utc('2026-12-24T00:10:00');
    expect(day(today, today)).toBe(now);
    expect(day(utc('2026-12-23T23:59:59'), today)).toBe(late);
    expect(day(utc('2026-12-22T23:59:59'), today)).toBe(before);
});

test('a day of 23 or 25 hours is one day', () => {
    vi.stubEnv('TZ', 'Europe/Rome');
    // 29 March has 23 hours: a day before this, by the clock, is still the 28th.
    const spring = Date.parse('2026-03-30T00:10:00+02:00') / 1000;
    expect(day(Date.parse('2026-03-29T00:10:00+01:00') / 1000, spring)).toBe('Yesterday');
    expect(day(Date.parse('2026-03-28T23:50:00+01:00') / 1000, spring)).toBe('28 March');
    // 25 October has 25: this is more than 24 before.
    const autumn = Date.parse('2026-10-26T00:30:00+01:00') / 1000;
    expect(day(Date.parse('2026-10-25T00:10:00+02:00') / 1000, autumn)).toBe('Yesterday');
    expect(day(Date.parse('2026-10-24T23:50:00+02:00') / 1000, autumn)).toBe('24 October');
});

test.each([
    [0.4, '0 s'], [45.9, '45 s'], [60, '1 min'], [86, '1 min 26 s'],
    [3 * 3600 + 300 + 7, '3 h 5 min'], [2 * 86_400 + 4 * 3600 + 59, '2 d 4 h'],
    [-3, '0 s'],
])('writes %s seconds as %s', (seconds, text) => {
    expect(duration(seconds)).toBe(text);
});

const told = (event_name: string, data: Record<string, string>): HistoryEvent => ({
    seq: 1, t_wall: 0, event_name, agent: 'a-1', severity: 'INFO', data,
});
const deployment = { workload: 'collector', workload_type: 'deployment' };
const cleanup = { workload: 'cleanup', workload_type: 'job' };

test.each([
    ['agent_registered', deployment, 'collector started a replica'],
    ['agent_registered', cleanup, 'cleanup started'],
    ['agent_terminated', { ...cleanup, outcome: 'failed', reason: 'RuntimeError: disk full' },
        'cleanup failed, RuntimeError: disk full'],
    ['agent_terminated', { ...deployment, outcome: 'failed' }, 'collector failed'],
    ['agent_terminated', { ...cleanup, outcome: 'succeeded' }, 'cleanup is done'],
    ['agent_terminated', { ...cleanup, outcome: 'cancelled' }, 'cleanup stopped'],
    ['agent_terminated', { ...deployment, outcome: 'cancelled' }, 'collector stopped a replica'],
    ['agent_error', { ...cleanup, reason: 'boom' }, null],
    ['agent_ready', deployment, null],
    ['agent_registered', {}, null],
])('tells %s of %o', (name, data, sentence) => {
    expect(event(told(name, data as Record<string, string>))).toBe(sentence);
});

test.each([
    [{ source: 'agent', caller: 'customer', outcome: 'ok' }, 'customer called buy of orders'],
    [{ source: 'gateway', caller: '/orders', outcome: 'ok' }, '/orders called buy of orders'],
    [{ source: 'gateway', outcome: 'ok' }, 'The gateway called buy of orders'],
    [{ source: 'mcp', outcome: 'interrupted', error: 'x' },
        'An AI assistant called buy of orders, interrupted'],
    [{ source: 'cli', outcome: '422', reason: 'no_courier', error: 'Nobody is free' },
        'The CLI called buy of orders: no_courier, Nobody is free'],
    [{ source: 'console', outcome: '500', error: 'RuntimeError: no' },
        'This console called buy of orders: RuntimeError: no'],
    // Of an older orchestrator.
    [{ client: 'cli', outcome: '404' }, 'A client called buy of orders: error 404'],
])('tells a call with %o', (data, sentence) => {
    const names = { service: 'orders', capability: 'buy' };
    const item = told('CAPABILITY_INVOKED', { ...names, ...data } as Record<string, string>);
    expect(recorded(item)).toBe(sentence);
    // Nothing that happened to a workload: an older orchestrator has them among the others.
    expect(event(item)).toBeNull();
});

test('tells several at once of a kind that can be', () => {
    expect(event(told('agent_registered', deployment), 5)).toBe('collector started 5 replicas');
    expect(event(told('agent_terminated', { ...deployment, outcome: 'cancelled' }), 2))
        .toBe('collector stopped 2 replicas');
});

test('takes from the run what the event does not say', () => {
    const run: Run = {
        id: 'a-1#1', agent: 'a-1', workload: 'cleanup', workloadId: null, isJob: true,
        revision: null, from: 0, to: 1, outcome: 'failed', reason: 'boom',
    };
    expect(event(told('agent_terminated', {}), 1, run)).toBe('cleanup failed, boom');
});
