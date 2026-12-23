import { afterEach, expect, test, vi } from 'vitest';
import { time } from './format';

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
