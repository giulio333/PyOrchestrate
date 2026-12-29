import { expect, test } from 'vitest';
import { EVENTS, line, lines, logs } from '../../api/fake';
import agents from '../../api/fixtures/agents.json';
import { joined, type LogFilters } from '../../api/logs';
import type { EngineState } from '../../api/state';
import type { LogsAnswer } from '../../api/types';
import {
    copied, cutWords, emptyWords, endWords, gapWords, levelNames, ofOneAgent, toneOf, withDays,
} from './words';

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

test('what is said after the lines, and nothing when there is nothing to say', () => {
    expect(endWords(state())).toEqual([]);
    const more = { ...state(), earlier: true };
    expect(endWords(more)).toEqual(['Earlier lines are only in the log files, if they are on']);
    expect(endWords({ ...more, filters: { ...ANY, level: 'error' } })).toEqual([
        'The last 100 errors of each agent are kept. The others are only in the log files, if they are on']);
    const again = 'The orchestrator was started again. The lines from before are only in the log files, if they are on';
    expect(endWords({ ...state(), restarted: true })).toEqual([again]);
    expect(endWords({ ...more, restarted: true }))
        .toEqual(['Earlier lines are only in the log files, if they are on', again]);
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
const nothing = (filters: Partial<LogFilters> = {}, changes: Partial<LogsAnswer> = {}) =>
    state([], { count: 0, level: 'INFO', ...changes }, { ...ANY, ...filters });

test('why there is no line', () => {
    expect(emptyWords(nothing(), data))
        .toEqual({ text: 'No lines yet', hint: COLLECTED, clear: false });
    // Chosen and running: a line under the level collected may have been written.
    for (const filters of [{ workload: 'collector' }, { agent: 'collector' }]) {
        expect(emptyWords(nothing(filters), data))
            .toEqual({ text: 'No lines of collector yet', hint: COLLECTED, clear: false });
    }
    expect(emptyWords(nothing({ workload: 'collector', agent: 'gone-1' }), data)).toEqual({
        text: 'No lines of gone-1 are kept',
        hint: 'Those of an agent that ended a while ago are only in its log file, if it is on', clear: true,
    });
    expect(emptyWords(nothing({ level: 'error' }, { count: 9 }), data))
        .toEqual({ text: 'No lines match', clear: true });
    // Nothing was written at all: the level that is asked for is not the reason.
    expect(emptyWords(nothing({ level: 'error' }), data).text).toBe('No lines yet');
});

test('a level has the look of its number, also one of the user', () => {
    const looks = (...numbers: number[]) =>
        numbers.map(level_no => toneOf(line(1, { level: 'CUSTOM', level_no })));
    expect(looks(10, 20, 30, 40, 50)).toEqual(['debug', 'info', 'warning', 'error', 'critical']);
    expect(looks(0, 5, 25, 35, 45, 60))
        .toEqual(['debug', 'debug', 'info', 'warning', 'error', 'critical']);
});

test('what was shortened is in the log file only when it is the message', () => {
    expect(cutWords(line(1))).toBeNull();
    expect(cutWords(line(1, { cut: true }))).toBe('Shortened. The log file, if it is on, has all of it');
    // The trace of a crash is not written there.
    expect(cutWords(line(1, { cut: true, trace: 'a.py:1 in f' }))).toBe('Shortened');
});

test('a line is copied as one, with the whole name of its agent', () => {
    const t = new Date(2026, 11, 24, 9, 5, 7, 42).getTime() / 1000;
    const agent = 'collector-8d92c4432a8f4df1a8801806c6700ee3';
    const rows = withDays(state([
        line(1, { t, agent, message: 'Read 120 values' }),
        line(2, { t, agent: 'report', level: 'ERROR', level_no: 40, message: 'No file',
            trace: 'report.py:9 in run\nKeyError', not_received: 2 }),
    ]).items, NOW);
    expect(rows.map(copied)).toEqual([
        `09:05:07.042 INFO ${agent} Read 120 values`, '2 lines of report not received',
        '09:05:07.042 ERROR report No file\nreport.py:9 in run\nKeyError',
    ]);
});

test('the levels to choose from', () => {
    expect(levelNames).toEqual([
        { value: '', label: 'All' }, { value: 'info', label: 'Info' },
        { value: 'warning', label: 'Warnings' }, { value: 'error', label: 'Errors' },
    ]);
});

test('the lines are of one agent, or of several', () => {
    const items = state(lines(1, 2)).items;
    expect(ofOneAgent(items)).toBe(true);
    expect(ofOneAgent([])).toBe(true);
    const other = state([line(3, { agent: 'other' })]).items;
    expect(ofOneAgent([...items, ...other])).toBe(false);
});
