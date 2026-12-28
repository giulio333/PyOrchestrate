// How some calls ended, taken together.
import type { ExpectedErrors, FailedCalls, MadeCalls } from '../api/types';

export interface Outcomes { expected: ExpectedErrors | null; failed: FailedCalls | null }

/** The sum of the counts, with what the last one says. */
function sum<T extends { count: number; last: number }>(found: (T | null | undefined)[]): T | null {
    const told = found.filter(item => item != null);
    if (!told.length) return null;
    const latest = told.reduce((a, b) => (b.last > a.last ? b : a));
    return { ...latest, count: told.reduce((total, { count }) => total + count, 0) };
}

export const outcomesOf = (calls: (Outcomes | MadeCalls)[]): Outcomes => ({
    expected: sum(calls.map(call => call.expected)),
    failed: sum(calls.map(call => call.failed)),
});
