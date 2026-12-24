import { expect, test } from 'vitest';
import { filtersOf, logsHref, withFilters } from './filters';

const of = (search: string) => filtersOf(new URLSearchParams(search));

test('the address says what is chosen, and a level that is none is no choice', () => {
    expect(of('')).toEqual({ workload: '', agent: '', level: '', text: '' });
    expect(of('workload=a&agent=b&level=warning&text=late'))
        .toEqual({ workload: 'a', agent: 'b', level: 'warning', text: 'late' });
    expect(of('level=LOUD').level).toBe('');
    expect(of('level=debug').level).toBe('');
});

test('a link has only what it asks for, whatever the name', () => {
    expect(logsHref({})).toBe('/logs');
    expect(logsHref({ workload: 'collector' })).toBe('/logs?workload=collector');
    expect(logsHref({ agent: 'a/b' })).toBe('/logs?agent=a%2Fb');
    expect(of(logsHref({ agent: 'a/b <i>x</i> & 100%' }).split('?')[1]!).agent)
        .toBe('a/b <i>x</i> & 100%');
});

test('a change leaves the others, and takes off what is empty', () => {
    const next = (search: string, values: Parameters<typeof withFilters>[1]) =>
        withFilters(new URLSearchParams(search), values).toString();
    expect(next('workload=a&level=error', { text: 'x' })).toBe('workload=a&level=error&text=x');
    expect(next('workload=a&level=error', { level: '' })).toBe('workload=a');
    expect(next('workload=a&agent=a-1&text=x', { workload: 'b' })).toBe('workload=b&text=x');
    expect(next('workload=a', { agent: 'a-1' })).toBe('workload=a&agent=a-1');
    // The same choice has one address, whatever was chosen first.
    expect(next('text=x', { level: 'error', workload: 'a' })).toBe('workload=a&level=error&text=x');
});
