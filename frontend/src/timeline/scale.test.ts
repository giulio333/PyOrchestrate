import { afterEach, expect, test, vi } from 'vitest';
import { percent, ticks } from './scale';

afterEach(() => vi.unstubAllEnvs());

const utc = (text: string) => Date.parse(`${text}Z`) / 1000;
const wall = (t: number) => new Date(t * 1000).toTimeString().slice(0, 8);

test('places a time in percent of the range, also outside it', () => {
    expect(percent(100, 1000, 900)).toBe(0);
    expect(percent(550, 1000, 900)).toBe(50);
    expect(percent(1000, 1000, 900)).toBe(100);
    expect(percent(10, 1000, 900)).toBe(-10);
    // Where the Timeline ends an open run, for the drawing to slide into.
    expect(percent(1900, 1000, 900)).toBe(200);
});

test.each(['UTC', 'Europe/Rome', 'Asia/Kolkata', 'Australia/Lord_Howe'])(
    'ticks on round local times in %s', zone => {
        vi.stubEnv('TZ', zone);
        const now = utc('2026-12-23T12:07:31');
        for (const [range, step] of [[900, 180], [3600, 900], [21_600, 3600], [86_400, 14_400]] as const) {
            const found = ticks(now, range);
            expect(found).toHaveLength(Math.round(range / step));
            for (const t of found) {
                const [h, m, s] = wall(t).split(':').map(Number) as [number, number, number];
                expect((h * 3600 + m * 60 + s) % step).toBe(0);
                expect(t).toBeGreaterThanOrEqual(now - range);
                expect(t).toBeLessThanOrEqual(now);
            }
            expect(found).toEqual([...found].sort((a, b) => a - b));
        }
    },
);

test.each([
    ['2026-03-29T10:00:00', ['12:00', '16:00', '20:00', '00:00', '04:00', '08:00', '12:00']],
    ['2026-10-25T11:00:00', ['16:00', '20:00', '00:00', '04:00', '08:00', '12:00']],
])('ticks across the change of daylight saving at %s', (at, expected) => {
    vi.stubEnv('TZ', 'Europe/Rome');
    expect(ticks(utc(at), 86_400).map(t => wall(t).slice(0, 5))).toEqual(expected);
});

test('the hour that comes twice is ticked twice', () => {
    vi.stubEnv('TZ', 'Europe/Rome');
    const found = ticks(utc('2026-10-25T03:00:00'), 21_600);
    expect(found.map(t => wall(t).slice(0, 5))).toEqual(
        ['23:00', '00:00', '01:00', '02:00', '02:00', '03:00', '04:00'],
    );
});
