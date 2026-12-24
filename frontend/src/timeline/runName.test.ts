import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { runName } from './runName';
import type { Run } from './runs';

beforeEach(() => vi.stubEnv('TZ', 'UTC'));
afterEach(() => vi.unstubAllEnvs());

const NOW = Date.parse('2026-12-23T14:12:00Z') / 1000;
const run = (changes: Partial<Run>): Run => ({
    id: 'a#1', agent: 'a', workload: 'collec...', workloadId: null, isJob: false,
    revision: 5, from: NOW - 300, to: null, outcome: null, reason: null, ...changes,
});

test.each([
    [{}, false, 'collector, revision 5, running since 14:07'],
    [{ from: null }, false, 'collector, revision 5, running'],
    [{ revision: null }, false, 'collector, running since 14:07'],
    [{ to: NOW - 180, outcome: 'failed' as const, reason: 'disk full' }, true,
        'collector, failed at 14:09, disk full'],
    [{ to: NOW - 180, outcome: 'failed' as const }, false,
        'collector, revision 5, failed at 14:09'],
    [{ to: NOW - 180, outcome: 'done' as const }, true, 'collector, done at 14:09'],
    [{ to: NOW - 180, outcome: 'stopped' as const }, false,
        'collector, revision 5, stopped at 14:09'],
    [{ from: NOW - 86_400 }, false, 'collector, revision 5, running since 22 Dec 14:12'],
])('names the run %o', (changes, isJob, name) => {
    expect(runName(run(changes), 'collector', isJob, NOW)).toBe(name);
});
