import { expect, test } from 'vitest';
import { job, workload } from '../timeline/fake';
import { isOpen, neverRan } from './jobs';

test('a Job that never ran is told from one that goes on', () => {
    const idle = job('idle', { runs_started: 0, start: 'manual' });
    expect([neverRan(idle), isOpen(idle)]).toEqual([true, false]);
    expect([neverRan(job('goes-on')), isOpen(job('goes-on'))]).toEqual([false, true]);
    const ended = job('ended', { result: 'failed' });
    expect([neverRan(ended), isOpen(ended)]).toEqual([false, false]);
});

test('a Deployment is neither', () => {
    expect([neverRan(workload('web')), isOpen(workload('web'))]).toEqual([false, false]);
});
