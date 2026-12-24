import { expect, test } from 'vitest';
import { EVENTS, line, lines, logs } from '../../api/fake';
import agents from '../../api/fixtures/agents.json';
import { joined, type LogFilters } from '../../api/logs';
import type { EngineState } from '../../api/state';
import type { LogsAnswer } from '../../api/types';
import { emptyWords, gapWords, isError, isWarning, levelNames, topWords, withDays } from './words';

const ANY: LogFilters = { workload: '', agent: '', level: '', text: '' };
const NOW = new Date(2026, 11, 24, 15, 0).getTime() / 1000;
const DAY = 86_400;
const state = (found = lines(1, 1), changes: Partial<LogsAnswer> = {}, filters = ANY) =>
    joined(null, logs(found, changes), filters);
const data = { agents: agents.body.data.agents, events: EVENTS } as unknown as EngineState;

test('what is missing, in words', () => {
    const gap = { kind: 'gap', id: 'x' } as const;
    expect(gapWords({ ...gap, why: 'not received', count: 340, agent: 'sensors-1' }))
        .toBe('340 lines of sensors-1 not received');
    expect(gapWords({ ...gap, why: 'not received', count: 1, agent: 'sensors-1' }))
        .toBe('1 line of sensors-1 not received');
    expect(gapWords({ ...gap, why: 'not received', count: 12, agent: null }))
        .toBe('12 lines not received');
    expect(gapWords({ ...gap, why: 'skipped', count: 340, agent: null })).toBe('340 lines skipped');
});

test('what is said on top, and nothing when there is nothing to say', () => {
    expect(topWords(state(), ANY)).toEqual([]);
    const more = { ...state(), earlier: true };
    expect(topWords(more, ANY)).toEqual(['Earlier lines are in the log files']);
    expect(topWords(more, { ...ANY, level: 'error' })).toEqual([
        'The last 100 errors of each agent are kept. The others are in the log files']);
    const again = 'The orchestrator was started again. The lines from before are in the log files';
    expect(topWords({ ...state(), restarted: true }, ANY)).toEqual([again]);
    expect(topWords({ ...more, restarted: true }, ANY))
        .toEqual([again, 'Earlier lines are in the log files']);
});

test('a day is named where it is not today, or not that of the line before', () => {
    const at = (seq: number, t: number) => line(seq, { t });
    const told = (...found: ReturnType<typeof line>[]) => withDays(state(found).items, NOW)
        .map(item => (item.kind === 'day' ? item.text : item.kind === 'line' ? item.line.seq : item.why));
    expect(told(at(1, NOW - 60), at(2, NOW))).toEqual([1, 2]);
    expect(told(at(1, NOW - 2 * DAY), at(2, NOW - DAY), at(3, NOW - DAY + 5), at(4, NOW)))
        .toEqual(['22 December', 1, 'Yesterday', 2, 3, 'Today', 4]);
    // With what is missing in between.
    expect(told(at(1, NOW - DAY), { ...at(2, NOW), not_received: 3 }))
        .toEqual(['Yesterday', 1, 'not received', 'Today', 2]);
});

const COLLECTED = 'Agents write here with self.logger. Lines from INFO up are collected';
const nothing = (changes: Partial<LogsAnswer> = {}) =>
    state([], { count: 0, level: 'INFO', ...changes });

test('why there is no line', () => {
    expect(emptyWords(nothing(), ANY, data))
        .toEqual({ text: 'No lines yet', hint: COLLECTED, clear: false });
    // Chosen and running: a line under the level collected may have been written.
    for (const filters of [{ ...ANY, workload: 'collector' }, { ...ANY, agent: 'collector' }]) {
        expect(emptyWords(nothing(), filters, data))
            .toEqual({ text: 'No lines of collector yet', hint: COLLECTED, clear: false });
    }
    expect(emptyWords(nothing(), { ...ANY, workload: 'collector', agent: 'gone-1' }, data)).toEqual({
        text: 'No lines of gone-1 are kept',
        hint: 'Those of an agent that ended a while ago are only in its log file', clear: true,
    });
    expect(emptyWords(nothing({ count: 9 }), { ...ANY, level: 'error' }, data))
        .toEqual({ text: 'No lines match', clear: true });
    // Nothing was written at all: the level that is asked for is not the reason.
    expect(emptyWords(nothing(), { ...ANY, level: 'error' }, data).text).toBe('No lines yet');
});

test('a level of the user is told by its number', () => {
    const alert = line(1, { level: 'ALERT', level_no: 45 });
    const audit = line(1, { level: 'AUDIT', level_no: 35 });
    expect([isError(alert), isWarning(alert)]).toEqual([true, false]);
    expect([isError(audit), isWarning(audit)]).toEqual([false, true]);
    expect([isError(line(1)), isWarning(line(1))]).toEqual([false, false]);
});

test('the levels to choose from', () => {
    expect(levelNames).toEqual([
        { value: '', label: 'All levels' }, { value: 'info', label: 'Info and above' },
        { value: 'warning', label: 'Warnings and errors' }, { value: 'error', label: 'Errors' },
    ]);
});
