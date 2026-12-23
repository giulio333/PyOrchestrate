import { expect, test } from 'vitest';
import { job, live, workload } from '../timeline/fake';
import { search } from './search';

const workloads = [workload('collector'), job('nightly-report'), workload('reports/night shift')];
const agents = [
    live('collector', 'collector'), live('collector-9f2', 'collector'),
    live('report-worker', 'nightly-report'), { ...live('lonely-collector', 'x'), workload: null },
];
const labels = (query: string) => search(query, workloads, agents).map(item => item.label);

test('finds nothing for no text', () => {
    expect(labels('')).toEqual([]);
    expect(labels('   ')).toEqual([]);
});

test('puts first what begins with the text, whatever the case', () => {
    expect(labels('REPORT'))
        .toEqual(['reports/night shift', 'report-worker', 'nightly-report']);
});

test('gives a name once, and leaves out an agent without a workload', () => {
    expect(labels('collector')).toEqual(['collector', 'collector-9f2']);
});

test('opens the workload, of an agent too', () => {
    expect(search('report-w', workloads, agents))
        .toEqual([{ label: 'report-worker', href: '/workloads/nightly-report' }]);
    expect(search('night shift', workloads, agents)[0]!.href)
        .toBe('/workloads/reports%2Fnight%20shift');
});

test('gives eight at most', () => {
    const many = Array.from({ length: 20 }, (_, i) => workload(`web-${i}`));
    expect(search('web', many, [])).toHaveLength(8);
});
