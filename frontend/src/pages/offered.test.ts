import { describe, expect, test } from 'vitest';
import type { Connections, MadeCalls } from '../api/types';
import { servicesOf, usedIn, useOf } from './offered';

const call = (
    workload: string, capability: string, last: number, changes: Partial<MadeCalls> = {},
): MadeCalls => ({
    from: { kind: 'client', name: 'cli' }, service: 'any', workload, capability,
    count: 1, last, running: 0, expected: null, failed: null, ...changes,
});

const connections = {
    services: [
        { name: 'sensors', workload: 'sensor' }, { name: 'probe', workload: 'sensor' },
        { name: 'store', workload: 'publisher' },
    ],
    routes: [
        { address: '/readings', service: 'sensors', capabilities: ['latest'] },
        { address: '/probe', service: 'probe', capabilities: ['latest', 'reset'] },
        { address: '/store', service: 'store', capabilities: ['latest'] },
    ],
    calls: [call('sensor', 'latest', 10), call('sensor', 'latest', 30), call('publisher', 'latest', 90)],
} as unknown as Connections;

describe('what a workload offers', () => {
    test('the Services that lead to it', () => {
        expect(servicesOf(connections, 'sensor')).toEqual(['sensors', 'probe']);
        expect(servicesOf(connections, 'collector')).toEqual([]);
    });

    test('the last call and the addresses are of this workload only', () => {
        expect(useOf(connections, 'sensor', 'latest'))
            .toMatchObject({ last: 30, addresses: ['/readings', '/probe'] });
    });

    test('one that was never called, and that no Route opens', () => {
        expect(useOf(connections, 'sensor', 'history')).toEqual(
            { last: null, addresses: [], count: 0, expected: null, failed: null });
    });

    test('its calls and how they ended, of all who call it', () => {
        const calls = [
            call('sensor', 'latest', 10, {
                count: 60, expected: { count: 3, last: 9, reason: 'late', message: 'Late' },
            }),
            call('sensor', 'latest', 30, {
                count: 40, expected: { count: 1, last: 29, reason: 'no_courier', message: 'None' },
                failed: { count: 1, last: 5, message: 'no' },
            }),
            call('publisher', 'latest', 90, { failed: { count: 9, last: 5, message: 'no' } }),
        ];
        const use = useOf({ ...connections, calls }, 'sensor', 'latest');
        expect(usedIn(use, 33))
            .toBe('Called now · 100 calls · 4 expected errors (last: no_courier) · 1 failed');
        expect(usedIn(use, 60)).toMatch(/^Called 30 s ago · 100 calls · /);
    });

    test('with no error to tell of', () => {
        const told = (calls: MadeCalls[]) =>
            usedIn(useOf({ ...connections, calls }, 'sensor', 'latest'), 60);
        expect(told([call('sensor', 'latest', 30)])).toBe('Called 30 s ago · 1 call');
        expect(told([])).toBe('Never called');
    });
});
