import { describe, expect, test } from 'vitest';
import type { Connections } from '../api/types';
import { servicesOf, useOf } from './offered';

const call = (workload: string, capability: string, last: number) => ({
    from: { kind: 'client' as const, name: 'cli' }, service: 'any', workload, capability,
    count: 1, last, running: 0,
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
            .toEqual({ last: 30, addresses: ['/readings', '/probe'] });
    });

    test('one that was never called, and that no Route opens', () => {
        expect(useOf(connections, 'sensor', 'history')).toEqual({ last: null, addresses: [] });
    });
});
