import { expect, test } from 'vitest';
import { describeAs, jobEdits } from './edits';
import { named, viewWith } from './fake';

const PATH = ['deployments', 'publisher', 'description'];
const described = (text?: string) => viewWith(all => {
    if (text !== undefined) all.deployments.publisher!.description = text;
});
const write = (text: string, before?: string) =>
    describeAs('deployments', 'publisher', text)(described(before), []);

test('it is written as a text, whatever it looks like', () => {
    expect(write('Sends the readings.')).toEqual([{ op: 'set', path: PATH, string: 'Sends the readings.' }]);
    expect(write('10.0')).toEqual([{ op: 'set', path: PATH, string: '10.0' }]);
});

test('emptied, it goes with its field', () => {
    expect(write('', 'Sends the readings.')).toEqual([{ op: 'remove', path: PATH }]);
    expect(write('  ', 'Sends the readings.')).toEqual([{ op: 'remove', path: PATH }]);
    expect(write(' ')).toEqual([]);
});

test('it is not given to a workload that is gone', () => {
    expect(() => describeAs('jobs', 'gone', 'Lost.')(described(), []))
        .toThrow('the Job gone is no longer there');
});

test('a Job of the program brings its own', () => {
    const job = named('nightly');
    const path = ['jobs', 'nightly', 'description'];
    expect(jobEdits(job)({}, []).some(edit => edit.path[2] === 'description')).toBe(false);
    job.view.description = 'Sends the report.';
    expect(jobEdits(job)({}, [])).toContainEqual({ op: 'set', path, string: 'Sends the report.' });
});
