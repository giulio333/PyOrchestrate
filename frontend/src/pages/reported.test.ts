import { describe, expect, test } from 'vitest';
import type { ReportedField, ReportedReplica } from '../api/types';
import { cellOf, columnsOf, isFigure, saidAt } from './reported';

const field = (name: string, description: string | null = null): ReportedField =>
    ({ name, schema: { type: 'integer' }, description });

const replica = (
    values: ReportedReplica['values'], changes: Partial<ReportedReplica> = {},
): ReportedReplica => ({
    workload: 'queue', agent: 'queue', attempt: 1, ended: false, at: 1000,
    fields: Object.keys(values).map(name => field(name)), values, ...changes,
});

describe('the columns', () => {
    test('are the fields in their order, with what they mean', () => {
        const fields = [field('pending', 'Messages waiting'), field('done')];
        expect(columnsOf([replica({}, { fields }), replica({}, { fields })])).toEqual([
            { name: 'pending', description: 'Messages waiting' }, { name: 'done', description: null },
        ]);
    });

    test('are those of every version of the agent, described by the one that does', () => {
        const older = replica({}, { fields: [field('pending'), field('failed')] });
        const newer = replica({}, { fields: [field('retried'), field('pending', 'Waiting')] });
        expect(columnsOf([older, newer])).toEqual([
            { name: 'pending', description: 'Waiting' }, { name: 'failed', description: null },
            { name: 'retried', description: null },
        ]);
    });
});

describe('a cell', () => {
    test.each([
        [18204, '18,204'], [0, '0'], [-3, '-3'], [1234.5678, '1,234.568'], [1 / 3, '0.333'],
        [0.00001, '0.00001'], [1e21, '1e+21'],
        [true, 'true'], [false, 'false'], [null, 'null'], ['busy', 'busy'], ['', ''],
    ])('of %j reads %j', (value, text) => {
        expect(cellOf(replica({ value }), 'value')).toBe(text);
    });

    test('is empty where the replica does not have the field', () => {
        expect(cellOf(replica({ pending: 1 }), 'failed')).toBe('');
        expect(cellOf(replica({ pending: 1 }), 'constructor')).toBe('');
    });
});

test('a field is of figures if a replica has one there', () => {
    const replicas = [replica({ pending: null, state: 'busy' }), replica({ pending: 3 })];
    expect(isFigure(replicas, 'pending')).toBe(true);
    expect(isFigure(replicas, 'state')).toBe(false);
    expect(isFigure(replicas, 'constructor')).toBe(false);
});

test('the age is in one unit, and tells the last words of an attempt', () => {
    expect(saidAt(replica({}), 1003)).toBe('Now');
    // The clock of an answer read before it.
    expect(saidAt(replica({}), 999)).toBe('Now');
    expect(saidAt(replica({}), 1042)).toBe('42 s ago');
    expect(saidAt(replica({}, { ended: true }), 1000 + 125)).toBe('2 min ago, ended');
});
