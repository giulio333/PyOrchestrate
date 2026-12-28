import { expect, test } from 'vitest';
import type { MadeCalls } from '../../api/types';
import { called, deployment, expected, failed, from, given, modelOf, written } from './fake';
import { labelsOf } from './labels';
import { layout } from './layout';
import { lit } from './lighting';

const mapped = (calls: MadeCalls[]) => {
    const model = modelOf(given({
        services: [{ name: 'store', workload: 'publisher' }],
        workloads: [
            deployment('collector', { written_calls: [written('store', 'save')] }),
            deployment('publisher', { capabilities: ['save'] }),
        ],
        calls,
    }));
    return { model, placed: layout(model, 1400, text => text.length * 8) };
};
const by = (name: string, changes: Partial<MadeCalls>) =>
    called(from(name, 'client'), 'store', 'publisher', changes);

test('two clients that share a line share its label, with a sign for each kind', () => {
    const { model, placed } = mapped([
        by('mcp_server', failed(3)), by('cli', { ...expected(2), ...failed(1) }),
        by('web_interface', expected(4)),
    ]);
    expect(labelsOf(model, placed, null, false)).toEqual([expect.objectContaining({
        marks: [{ kind: 'failed', count: 4 }, { kind: 'expected', count: 4 }],
        capabilities: [], isLit: false,
    })]);
});

test('without errors there are labels only on what is lit', () => {
    const { model, placed } = mapped([]);
    expect(labelsOf(model, placed, null, false)).toEqual([]);
    const pointed = labelsOf(model, placed, lit(model, 'workload:collector'), false);
    expect(pointed).toEqual([expect.objectContaining(
        { marks: [], capabilities: ['save'], isLit: true })]);
});
