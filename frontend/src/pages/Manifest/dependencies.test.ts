import { expect, test } from 'vitest';
import type { ManifestView } from '../../api/types';
import { dependOn, type Edit, jobEdits, removeDeployment, removeJob } from './edits';
import { manifest, named, viewWith } from './fake';
import { dependenciesOf, exists, keyOf } from './fields';

/** `publisher` depends on `names`, beside a Job `migrate`. */
const view = (...names: string[]) => viewWith(all => {
    all.jobs = { migrate: { agent: 'Collector' } };
    if (names.length) all.deployments.publisher!.dependsOn = names;
});
const choices = (now: ManifestView, was = now) =>
    dependenciesOf(manifest({ view: was }), now, 'deployments', 'publisher');
const make = (on: string, wanted: boolean, now: ManifestView, was = now): Edit[] =>
    dependOn('deployments', 'publisher', on, wanted, choices(now, was).order)(now, []);
const PATH = ['deployments', 'publisher', 'dependsOn'];
const set = (...strings: string[]) => [{ op: 'set', path: PATH, strings }];

test('a workload may depend on any other of the manifest, never on itself', () => {
    expect(choices(view())).toMatchObject({ chosen: [], was: [], names: ['collector', 'migrate'] });
});

test('one that only the program applied can be left, and taken back', () => {
    expect(choices(view('nightly')).names).toEqual(['collector', 'migrate', 'nightly']);
    expect(choices(view(), view('nightly')).names).toContain('nightly');
});

test('a dependency is added and removed, the last one with the field', () => {
    expect(make('collector', true, view())).toEqual(set('collector'));
    expect(make('migrate', false, view('collector', 'migrate'))).toEqual(set('collector'));
    expect(make('collector', false, view('collector'))).toEqual([{ op: 'remove', path: PATH }]);
    expect(make('collector', true, view('collector'))).toEqual([]);
});

test('put back, it is where it was', () => {
    const was = view('migrate', 'collector');
    expect(make('migrate', true, view('collector'), was)).toEqual(set('migrate', 'collector'));
});

test('what is removed is no longer depended on', () => {
    const live = manifest({ view: view('collector', 'migrate') });
    expect(removeDeployment('collector', live)(live.view, [])).toContainEqual(set('migrate')[0]);
    expect(removeJob('migrate')(live.view, [])).toEqual([
        ...set('collector'), { op: 'remove', path: ['jobs', 'migrate'] },
    ]);
    // The program goes on with the Job: it can still be depended on.
    expect(removeJob('migrate', true)(live.view, []))
        .toEqual([{ op: 'remove', path: ['jobs', 'migrate'] }]);
});

test('a Job of the program brings what it depends on', () => {
    const job = named('nightly');
    job.view.dependsOn = ['collector'];
    expect(jobEdits(job)({}, [])).toContainEqual(
        { op: 'set', path: ['jobs', 'nightly', 'dependsOn'], strings: ['collector'] });
});

test('the form has a control only for what it lists', () => {
    const form = { live: manifest({ view: view() }), view: view(), known: [], overriding: [] };
    expect(exists(form, keyOf([...PATH, 'migrate']))).toBe(true);
    expect(exists(form, keyOf([...PATH, 'gone']))).toBe(false);
});
