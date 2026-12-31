import { describe, expect, test } from 'vitest';
import type { ManifestChange } from '../../api/types';
import { job, workload } from '../../timeline/fake';
import { type DraftState, formOf, START } from './draft';
import { placeOf } from './entries';
import { manifest, named, VIEW, viewWith } from './fake';
import { keyOf } from './fields';
import { type DraftAction, reduce } from './reduce';
import { changeRows } from './rows';
import {
    codeJobs, fieldName, fileOf, hintedSettings, jobState, namesInUse, noteOf, readyHint, wasHint,
} from './words';

const after = (...actions: DraftAction[]) => actions.reduce(reduce, START);
const received = (changes = {}): DraftAction =>
    ({ type: 'received', live: manifest(changes), asked: 1 });
const TWO = viewWith(view => {
    view.deployments.collector!.replicas = 2;
    view.deployments.collector!.config!.interval = { text: '0.5' };
    view.configMaps.site!.source = { string: 'floor-3' };
});
const drafted = (view = TWO): DraftAction[] =>
    [received(), { type: 'sent' }, { type: 'edited', yaml: 'two', view }];
const change = (kind: string, name: string, action: string, detail = ''): ManifestChange =>
    ({ kind, name, action, detail });
const previewed = (...changes: ManifestChange[]): DraftAction =>
    ({ type: 'previewed', yaml: 'two', instance: 'one', generation: 4, changes, jobs: {} });
const rowsOf = (view: typeof TWO, ...changes: ManifestChange[]) =>
    changeRows(after(...drafted(view), previewed(...changes)));

describe('the note says one thing', () => {
    const LIMIT = keyOf(['configMaps', 'site', 'limit']);
    const note = (state: DraftState, current = true) => noteOf(state, current);

    test('read only and why, before anything else', () => {
        const state = after(received({ can_apply: false, read_only: 'Start it with x.' }),
            { type: 'typed', yaml: 'bad' },
            { type: 'checked', yaml: 'bad', view: null, error: 'line 1', unchecked: false });
        expect(note(state)).toEqual({ note: 'Read only. Start it with x.' });
    });

    test('what is wrong with the draft', () => {
        const wrong = after(...drafted(), { type: 'typed', yaml: 'bad' });
        expect(note(wrong)).toEqual({ note: 'Checking your draft' });
        expect(note(reduce(wrong,
            { type: 'checked', yaml: 'bad', view: null, error: 'line 2, column 1', unchecked: false })))
            .toEqual({ note: 'line 2, column 1', tone: 'bad' });
        expect(note(after(...drafted(), { type: 'sent' },
            { type: 'failed', key: LIMIT, value: '[', detail: 'to finish' })))
            .toEqual({ note: 'site limit: to finish', tone: 'bad' });
    });

    test('that there is a draft, and how much it changes once the server has said it', () => {
        // One edit of a ConfigMap may replace the replicas of many Deployments.
        expect(note(after(...drafted())).note)
            .toBe('You have a draft. Nothing changes until you apply it.');
        const count = (...changes: ManifestChange[]) =>
            note(after(...drafted(), previewed(...changes))).note;
        expect(count(change('configMap', 'site', 'update')))
            .toBe('Your draft has 1 change. Nothing changes until you apply it.');
        expect(count(change('configMap', 'site', 'update'),
            change('deployment', 'collector', 'rollout')))
            .toBe('Your draft has 2 changes. Nothing changes until you apply it.');
        expect(count()).toBe('Your draft says what is already running');
        const comment = after(received(), { type: 'typed', yaml: '# why' },
            { type: 'checked', yaml: '# why', view: VIEW, error: null, unchecked: false });
        expect(note(comment).note).toBe('Your draft says what is already running');
    });

    test('that it was applied, that nothing answers, or that the page follows', () => {
        const state = after(...drafted(), previewed(change('deployment', 'collector', 'update')),
            { type: 'submitted', what: 'apply' }, { type: 'applied', at: 5 });
        expect(note(state)).toEqual({ note: 'Applied', tone: 'good' });
        const read = reduce(state, { type: 'received', live: manifest({ generation: 5 }), asked: 6 });
        expect(note(read)).toEqual({ note: 'Applied', tone: 'good' });
        expect(note(read, false)).toEqual({ note: 'This is the last known state' });
        expect(note(after(received()))).toEqual({ note: 'The page follows the orchestrator' });
    });
});

describe('a row of the changes', () => {
    test('names each field, from and to, and what it does to what runs', () => {
        expect(rowsOf(TWO, change('deployment', 'collector', 'rollout', 'config changed, replicas 1 -> 2'),
            change('configMap', 'site', 'update'))).toEqual([
            {
                name: 'collector', removed: false, at: placeOf('deployments', 'collector'),
                effect: 'Replaces 1 replica, config changed',
                fields: [{ field: 'replicas', before: '1', after: '2' },
                    { field: 'interval', before: '1.0', after: '0.5' }],
            },
            {
                name: 'ConfigMap site', removed: false, at: placeOf('configMaps', 'site'), effect: '',
                fields: [{ field: 'source', before: 'floor-2', after: 'floor-3' }],
            },
        ]);
    });

    test('says where a value comes from', () => {
        const view = viewWith(all => {
            const item = all.deployments.collector!;
            item.config = { source: { string: 'here' }, limit: { text: '7' } };
            item.configRefs = {};
            delete all.configMaps.site!.limit;
            all.configMaps.site!.note = { string: '' };
        });
        const [deployment, map] = rowsOf(view,
            change('deployment', 'collector', 'update', 'config source changed'),
            change('configMap', 'site', 'update'));
        expect(deployment!.fields).toEqual([
            { field: 'source', before: 'site.source', after: 'here' },
            { field: 'limit', before: 'class default', after: '7' },
            { field: 'interval', before: '1.0', after: 'class default' },
        ]);
        expect(deployment!.effect).toBe('config source changed');
        expect(map!.fields).toEqual([
            { field: 'note', before: 'not set', after: '""' },
            { field: 'limit', before: '10.0', after: 'not set' },
        ]);
    });

    test('of the code, told as such', () => {
        const live = manifest({ code_only: [
            { path: ['deployments', 'collector', 'config', 'limit'], text: null }] });
        const view = viewWith(all => { all.deployments.collector!.config!.limit = { text: '7' }; });
        const state = [{ type: 'received', live, asked: 1 }, ...drafted(view).slice(1),
            previewed(change('deployment', 'collector', 'rollout'))]
            .reduce((all, action) => reduce(all, action as DraftAction), START);
        expect(changeRows(state)[0]!.fields)
            .toEqual([{ field: 'limit', before: 'the one set in code', after: '7' }]);
    });

    test('added and removed are told by the resource, named with its kind', () => {
        const view = viewWith(all => {
            all.gateway.routes!.pop();
            all.deployments.extra = { agent: 'Collector', replicas: 1 };
            all.services.app!.workload = 'extra';
        });
        expect(rowsOf(view, change('deployment', 'extra', 'create', 'replicas 1'),
            change('service', 'app', 'update', 'workload collector -> extra'),
            change('route', '/news', 'delete'),
            change('orchestrator', 'maxWorkers', 'update', '3 -> 4'))).toEqual([
            {
                name: 'extra', removed: false, at: placeOf('deployments', 'extra'), word: 'Added',
                fields: [], effect: 'replicas 1',
            },
            {
                name: 'Service app', removed: false, at: placeOf('services', 'app'), effect: '',
                fields: [{ field: 'workload', before: 'collector', after: 'extra' }],
            },
            // Nowhere to be found in the form.
            { name: 'Route /news', removed: true, word: 'Removed', fields: [], effect: '' },
            // Nothing differs in the view, and the server says it does: it is shown.
            {
                name: 'Worker slots', removed: false, at: placeOf('orchestrator'), fields: [],
                effect: '3 -> 4',
            },
        ]);
    });

    test('the worker slots are a value of their own', () => {
        const view = viewWith(all => { all.orchestrator.maxWorkers = 4; });
        expect(rowsOf(view, change('orchestrator', 'maxWorkers', 'update', '3 -> 4'))).toEqual([{
            name: 'Worker slots', removed: false, at: placeOf('orchestrator'), effect: '',
            fields: [{ field: undefined, before: '3', after: '4' }],
        }]);
    });

    test('is never without words', () => {
        expect(rowsOf(TWO, change('service', 'news', 'update'))[0]!.effect).toBe('Changed');
    });

    test('leads nowhere when the form does not have it', () => {
        const [service, route] = rowsOf(TWO, change('service', 'coded', 'update'),
            change('route', '/coded', 'update'));
        expect([service!.at, route!.at]).toEqual([undefined, undefined]);
    });

    test('a Route changes under its address', () => {
        const view = viewWith(all => {
            all.gateway.routes![0]!.service = 'news';
            all.gateway.routes![0]!.capabilities = [];
        });
        expect(rowsOf(view, change('route', '/capacity', 'update',
            'service app -> news, capabilities changed'))[0]).toEqual({
            name: 'Route /capacity', removed: false, at: placeOf('gateway', 'routes', 1),
            effect: 'capabilities changed',
            fields: [{ field: 'service', before: 'app', after: 'news' },
                { field: 'capabilities', before: 'status', after: 'none' }],
        });
    });
});

describe('a row of a Job', () => {
    const DOWNLOAD = {
        agent: 'Collector', config: { source: { string: 'wrong' } }, maxAttempts: 1, start: 'auto',
    };
    const withJob = (item: object | null) =>
        viewWith(all => { all.jobs = item ? { download: { ...DOWNLOAD, ...item } } : {}; });
    const rows = (live: typeof TWO, view: typeof TWO, ...changes: ManifestChange[]) =>
        changeRows([{ type: 'received', live: manifest({ view: live }), asked: 1 },
            ...drafted(view).slice(1), previewed(...changes)]
            .reduce((all, action) => reduce(all, action as DraftAction), START));

    test('names each field, from and to, and when it counts', () => {
        const view = withJob({
            config: { source: { string: 'right' } }, maxAttempts: 3, start: undefined });
        expect(rows(withJob({}), view, change('job', 'download', 'update',
            'config changed, maxAttempts 1 -> 3, used by the next run'))).toEqual([{
            name: 'download', removed: false, at: placeOf('jobs', 'download'),
            effect: 'config changed, used by the next run',
            // What is left out is the default, and no change.
            fields: [{ field: 'maxAttempts', before: '1', after: '3' },
                { field: 'source', before: 'wrong', after: 'right' }],
        }]);
    });

    test('tells what it depends on once, as the page has it', () => {
        const effect = 'depends on db and seed';
        expect(rows(withJob({}), withJob({ dependsOn: ['db', 'seed'] }),
            change('job', 'download', 'update', effect))[0]).toMatchObject({
            fields: [{ field: 'dependsOn', before: 'nothing', after: 'db, seed' }], effect: '',
        });
        // One that the page has not read.
        expect(rows(withJob(null), withJob({ dependsOn: ['db', 'seed'] }),
            change('job', 'download', 'update', effect))[0]).toMatchObject({ fields: [], effect });
    });

    test('tells a new description by its words, once', () => {
        const effect = 'description changed';
        expect(rows(withJob({}), withJob({ description: 'Gets the file.' }),
            change('job', 'download', 'update', effect))[0]).toMatchObject({
            fields: [{ field: 'description', before: 'none', after: 'Gets the file.' }], effect: '',
        });
        expect(rows(withJob(null), withJob({ description: 'Gets the file.' }),
            change('job', 'download', 'update', effect))[0]).toMatchObject({ fields: [], effect });
    });

    test('says whether a new one starts, and that one goes', () => {
        const effects = (...changes: ManifestChange[]) =>
            rows(withJob({}), withJob(null), ...changes)
                .map(({ name, word, effect, at }) => [name, word, effect, at]);
        expect(effects(change('job', 'now', 'create', 'starts now'),
            change('job', 'download', 'delete', 'stops the current run'))).toEqual([
            // Neither is in this draft: they lead nowhere.
            ['now', 'Added', 'starts now', undefined],
            ['download', 'Removed', 'stops the current run', undefined],
        ]);
    });

    test('leaves to the server what changes in one that the manifest did not have', () => {
        const words = 'managed by the manifest from now on, maxAttempts 1 -> 2, used by the next run';
        expect(rows(withJob(null), withJob({ maxAttempts: 2 }),
            change('job', 'download', 'update', words))[0])
            .toMatchObject({
                fields: [{ field: 'maxAttempts', before: '1', after: '2' }],
                effect: 'managed by the manifest from now on, used by the next run',
            });
    });
});

describe('a Job of the program that the draft takes over', () => {
    const JOB = named('nightly');
    const taken = (changes: object) =>
        viewWith(all => { all.jobs = { nightly: { ...JOB.view, ...changes } }; });
    const drafting = (view: typeof TWO): DraftAction[] => [received(),
        { type: 'opening', name: 'nightly' }, { type: 'opened', job: JOB, instance: 'one' },
        ...drafted(view).slice(1), { type: 'unopened', name: 'nightly' }];
    const words = 'managed by the manifest from now on, config changed, maxAttempts 2 -> 3, '
        + 'used by the next run';
    const row = (version: string) => changeRows(after(
        ...drafting(taken({ maxAttempts: 3, config: { url: { string: 'right' } } })),
        { ...previewed(change('job', 'nightly', 'update', words)), jobs: { nightly: version } } as
            DraftAction))[0]!;

    test('tells each field, from and to', () => {
        expect(row('n.1')).toMatchObject({
            fields: [{ field: 'maxAttempts', before: '2', after: '3' },
                { field: 'url', before: '"5"', after: 'right' },
                { field: 'ratio', before: '10.0', after: 'class default' }],
            effect: 'managed by the manifest from now on, config changed, used by the next run',
        });
    });

    test('of another version than the one read is told by the server', () => {
        expect(row('n.2').fields).toEqual([{ field: 'maxAttempts', before: '2', after: '3' }]);
    });

    test('says beside each field what it was', () => {
        const state = after(...drafting(taken({ config: { url: { string: 'right' } } })));
        const { live, view } = formOf(state);
        const hints = hintedSettings(live, view, 'nightly', [], 'jobs')
            .map(({ row: { field }, hint }) => [field, hint]);
        expect(hints).toEqual([['source', 'From a ConfigMap'], ['url', 'Was 5'],
            ['ratio', 'Was 10.0'], ['folder', 'Set in code']]);
    });

    test('is in the file, but for what is set in code of it', () => {
        const text = fileOf(after(...drafting(taken({}))), [job('nightly'), job('launched')]);
        expect(text.split('\n').filter(line => line.startsWith('#   ')))
            .toEqual(['#   "jobs.nightly.config.folder"', '#   "jobs.launched"']);
    });
});

test('the replicas of a Deployment beside their number', () => {
    expect(readyHint(undefined)).toBe('Not running yet');
    const three = { desired_replicas: 3, ready: 3, available: 3, active: 3 };
    expect(readyHint(workload('a', three))).toBe('3 ready');
    expect(readyHint(workload('a', { desired_replicas: 3, ready: 1, available: 1, starting: 2 })))
        .toBe('1 of 3 ready');
});

test('what a value was', () => {
    expect(wasHint('1', '1')).toBe('');
    expect(wasHint('1.0', '0.5')).toBe('Was 1.0');
    expect(wasHint('', 'a')).toBe('Was empty');
    expect(wasHint(undefined, 'a')).toBe('');
});

test('where a setting comes from, or what it was', () => {
    const live = manifest({ code_only: [
        { path: ['deployments', 'collector', 'config', 'limit'], text: '5' }] });
    const hint = (view: typeof TWO, field: string, overriding: string[] = [], name = 'collector') =>
        hintedSettings(live, view, name, overriding).find(({ row }) => row.field === field)?.hint;
    expect(hint(VIEW, 'source')).toBe('From a ConfigMap');
    expect(hint(VIEW, 'interval')).toBe('');
    expect(hint(VIEW, 'limit')).toBe('Set in code');
    expect(hint(VIEW, 'limit', [keyOf(['deployments', 'collector', 'config', 'limit'])]))
        .toBe('5 in code');
    expect(hint(VIEW, 'topic', [], 'publisher')).toBe('Class default');
    expect(hint(TWO, 'interval')).toBe('Was 1.0');
    const other = viewWith(view => {
        const item = view.deployments.collector!;
        item.config = { limit: { text: '7' }, source: { string: 'here' } };
        item.configRefs = { interval: { configMap: 'site', key: 'limit' } };
        view.deployments.publisher!.config = { topic: { string: 'a' } };
        view.deployments.extra = { agent: 'Collector', config: { limit: { text: '1' } } };
    });
    expect(hint(other, 'limit')).toBe('Was 5 in code');
    expect(hint(other, 'source')).toBe('Was site.source');
    expect(hint(other, 'interval')).toBe('Was 1.0');
    expect(hint(other, 'topic', [], 'publisher')).toBe('Was the class default');
    expect(hint(other, 'limit', [], 'extra')).toBe('');
    expect(hint(other, 'interval', [], 'extra')).toBe('Class default');
});

test('the settings of a Job say where they come from too', () => {
    const live = manifest({
        view: viewWith(view => {
            view.jobs = { nightly: {
                agent: 'Collector', config: { interval: { text: '1.0' } },
                configRefs: { source: { configMap: 'site' }, limit: { configMap: 'gone' } },
            } };
        }),
        code_only: [{ path: ['jobs', 'nightly', 'config', 'folder'], text: '"/y"' }],
    });
    const now = structuredClone(live.view);
    now.jobs!.nightly!.config!.interval = { text: '2.0' };
    const hints = hintedSettings(live, now, 'nightly', [], 'jobs')
        .map(({ row, hint }) => [row.field, hint]);
    expect(hints).toEqual([['source', 'From a ConfigMap'], ['limit', 'No longer there'],
        ['interval', 'Was 1.0'], ['folder', 'Set in code']]);
});

test('what a refused field is called', () => {
    const { routes } = after(received());
    const name = (...path: (string | number)[]) => fieldName(keyOf(path), routes);
    expect(name('deployments', 'collector', 'config', 'interval')).toBe('collector interval');
    expect(name('deployments', 'collector', 'configRefs', 'interval')).toBe('collector interval');
    expect(name('deployments', 'collector', 'replicas')).toBe('collector replicas');
    expect(name('services', 'app', 'workload')).toBe('app workload');
    // A Route by its path, whatever number it goes by.
    expect(name('gateway', 'routes', 2, 'path')).toBe('/news path');
    expect(name('gateway', 'routes', 2, 'capabilities', 'read')).toBe('/news read');
    expect(name('orchestrator', 'maxWorkers')).toBe('Worker slots');
});

test('the state of a Job', () => {
    expect(jobState(job('a', { runs_started: 0, active: 0 }))).toBe('Never run');
    // The words of the Overview.
    expect(jobState(job('a', { result: 'succeeded' }))).toBe('Done');
    expect(jobState(job('a', { result: 'failed' }))).toBe('Failed');
    expect(jobState(job('a', { result: 'cancelled' }))).toBe('Stopped');
    expect(jobState(job('a', { result: null, active: 0, starting: 1, stopping: 0 }))).toBe('Running');
    expect(jobState(job('a', { result: null, active: 1, starting: 0, stopping: 1 }))).toBe('Stopping');
    expect(jobState(job('a', { result: null, active: 0, starting: 0, stopping: 0 }))).toBe('Waiting');
});

describe('the Jobs that are set in code', () => {
    const WORKLOADS = [workload('app'), job('nightly'), job('managed'), job('launched')];
    const live = received({
        view: viewWith(all => { all.jobs = { managed: { agent: 'Collector' } }; }) });
    const names = (state: DraftState) => codeJobs(state, WORKLOADS).map(({ name }) => name);

    test('are those that neither the manifest nor the draft has', () => {
        expect(names(after(live))).toEqual(['nightly', 'launched']);
        const taken = viewWith(all => { all.jobs = { managed: {}, nightly: {} }; });
        expect(names(after(live, ...drafted(taken).slice(1)))).toEqual(['launched']);
    });

    test('are not joined by one of the manifest that the draft removes', () => {
        const removed = after(live, ...drafted(VIEW).slice(1));
        expect(names(removed)).toEqual(['nightly', 'launched']);
        expect(fileOf(removed, WORKLOADS)).not.toContain('managed');
    });

    test('are not joined by one just removed whose run is still stopping', () => {
        const [, , managed, launched] = WORKLOADS.map((item, i) =>
            ({ ...item, workload_id: `run-${i}` }));
        const left = [managed!, launched!];
        const state = after(live, { type: 'received', live: manifest({ generation: 5 }), asked: 2,
            workloads: left });
        expect(codeJobs(state, left).map(({ name }) => name)).toEqual(['launched']);
        expect(fileOf(state, left)).not.toContain('managed');
        // The program may give the name to another one.
        expect(codeJobs(state, [{ ...managed!, workload_id: 'other' }])).toHaveLength(1);
    });

    test('keep their names for themselves, and so do those of the draft', () => {
        const removed = after(live, ...drafted(VIEW).slice(1));
        // Not `managed`, which can be written again.
        expect(namesInUse(removed, VIEW, WORKLOADS))
            .toEqual(['collector', 'publisher', 'nightly', 'launched']);
        const view = viewWith(all => { all.jobs = { extra: {}, nightly: {} }; });
        expect(namesInUse(after(live), view, WORKLOADS))
            .toEqual(['collector', 'publisher', 'extra', 'nightly', 'launched']);
    });
});

describe('the file to keep', () => {
    const inCode = (...paths: string[][]) => paths.map(path => ({ path, text: null }));
    const file = (state: DraftState, ...workloads: Parameters<typeof fileOf>[1]) =>
        fileOf(state, workloads).split('\n').filter(line => line.startsWith('#   '));

    test('says what is not in it, whatever the names hold', () => {
        const live = after(received({ code_only: inCode(['deployments', 'two\nlines', 'config', 'x']) }));
        expect(fileOf(live, [workload('app'), job('nightly')])).toBe(
            '# Not in this file, set in code:\n'
            + '#   "deployments.two\\nlines.config.x"\n#   "jobs.nightly"\nlive');
        expect(fileOf(after(received()), [workload('app')])).toBe('live');
    });

    test('names only the Jobs, and what is set in code of them, that it does not hold', () => {
        const place = ['jobs', 'nightly', 'config'];
        const live = received({
            code_only: inCode([...place, 'folder'], [...place, 'limit']),
            view: viewWith(all => { all.jobs = { nightly: { agent: 'Collector' } }; }),
        });
        const view = viewWith(all => {
            all.jobs = { nightly: { agent: 'Collector', config: { limit: { text: '7' } } } };
        });
        const jobs = [job('nightly'), job('launched')];
        expect(file(after(live), ...jobs)).toHaveLength(3);
        expect(file(after(live, ...drafted(view).slice(1)), ...jobs))
            .toEqual(['#   "jobs.nightly.config.folder"', '#   "jobs.launched"']);
    });

    test('does not name what is set in code of a Job that the draft removes', () => {
        const live = received({
            code_only: inCode(['jobs', 'nightly', 'config', 'folder'], ['jobs', 'nightly', 'plugin']),
            view: viewWith(all => { all.jobs = { nightly: { agent: 'Collector' } }; }),
        });
        expect(file(after(live))).toHaveLength(2);
        expect(file(after(live, ...drafted(VIEW).slice(1)))).toEqual([]);
    });

    test('does not name what the draft has put in it', () => {
        const place = ['deployments', 'collector', 'config'];
        const code_only = inCode([...place, 'limit'], [...place, 'folder'], [...place, 'title'],
            ['services', 'jobs'], ['gateway', 'routes', '/jobs'], ['gateway', 'routes', 'a.local'],
            ['deployments', 'publisher', 'config'], ['orchestrator', 'run_id']);
        const view = viewWith(all => {
            const { collector, publisher } = all.deployments;
            collector!.config = { limit: { text: '7' } };
            collector!.configRefs = { title: { configMap: 'site', key: 'source' } };
            // Set in code as a whole: a value or two do not make it all of it.
            publisher!.config = { topic: { string: 'a' } };
            all.services.jobs = { workload: 'collector' };
            all.gateway.routes!.push({ path: '/jobs', service: 'jobs' });
        });
        const [first, ...rest] = [received({ code_only }), ...drafted(view).slice(1)];
        expect(file(after(first!))).toHaveLength(8);
        expect(file(after(first!, ...rest))).toEqual([
            '#   "deployments.collector.config.folder"', '#   "gateway.routes.a.local"',
            '#   "deployments.publisher.config"', '#   "orchestrator.run_id"',
        ]);
    });
});
