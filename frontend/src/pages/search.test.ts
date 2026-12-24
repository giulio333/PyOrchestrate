import { expect, test } from 'vitest';
import { job, live, workload } from '../timeline/fake';
import { workloadName, workloadHref, search } from './search';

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

test('the address of a workload is read back as its name, decoded once', () => {
    for (const name of ['a%2Fb', 'a/b', '100%', 'night shift', 'a <i>x</i>']) {
        expect(workloadName(workloadHref(name))).toEqual({ name, readable: true });
    }
    expect(workloadName('/workloads/reports/night%20shift'))
        .toEqual({ name: 'reports/night shift', readable: true });
});

test('an address that cannot be decoded names no workload', () => {
    expect(workloadName('/workloads/100%')).toEqual({ name: '100%', readable: false });
    expect(workloadName('/history')).toBeNull();
});
