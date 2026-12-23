import { afterEach, expect, test, vi } from 'vitest';
import type { HistoryEvent } from '../api/types';
import type { Run } from '../timeline/runs';
import { duration, event, time } from './format';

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

test('takes from the run what the event does not say', () => {
    const run: Run = {
        id: 'a-1#1', agent: 'a-1', workload: 'cleanup', workloadId: null, isJob: true,
        revision: null, from: 0, to: 1, outcome: 'failed', reason: 'boom',
    };
    expect(event(told('agent_terminated', {}), run)).toBe('cleanup failed, boom');
});
