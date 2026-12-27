import {
    environmentManager, focusManager, QueryClient, QueryObserver,
} from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { setToken } from '../../api/client';
import { type Answer, type Fake, fakeFetch } from '../../api/fake';
import wrongToken from '../../api/fixtures/error-wrong-token.json';
import { askForManifest, ENGINE_KEY, engineError, engineQuery } from '../../api/queries';
import type { EngineState } from '../../api/state';
import type { ManifestState, ManifestView } from '../../api/types';
import { baseOf, isPreviewed, viewOf, yamlOf } from './draft';
import { renameRoute, setString, setText } from './edits';
import { manifest, named, VIEW, viewWith } from './fake';
import { keyOf } from './fields';
import { DraftStore } from './store';
import { codeJobs } from './words';

const LIMIT = ['configMaps', 'site', 'limit'];
const REPLICAS = ['deployments', 'collector', 'replicas'];
const CHANGE = { kind: 'deployment', name: 'collector', action: 'update', detail: '' };
const REMOVAL = { kind: 'route', name: '/news', action: 'delete', detail: '' };

let fake: Fake;
let client: QueryClient;
let store: DraftStore;
let observer: ReturnType<typeof observe>;
let away: () => void;

const ok = (body: unknown): Answer => ({ status: 200, body });
const said = (status: number, detail: string): Answer => ({ status, body: { detail } });
const running = (changes: Partial<ManifestState> = {}) => ok(manifest(changes));
const withReplicas = (count: number) =>
    viewWith(view => { view.deployments.collector!.replicas = count; });
const drafted = (yaml: string, view: ManifestView = withReplicas(2)) => ok({ yaml, view });
const previewed = (...changes: object[]) => ok({ generation: 4, dry_run: true, changes, jobs: VERSIONS });

// One that is there, and one that the draft adds.
const VERSIONS = { nightly: 'a.1', extra: null };
const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
const sent = (path: string) => fake.calls.filter(call => call.path === `/api/manifest${path}`)
    .map(call => JSON.parse(String(call.init.body)) as Record<string, unknown>);
const setReplicas = (count: number) => () => [setText(REPLICAS, String(count))];

/** The next answers to a POST, in order; one may be waited for. */
function answers(...list: (Answer | Promise<Answer>)[]) {
    const plain = fetch;
    vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
        if (init.method !== 'POST' || !list.length) return plain(path, init);
        fake.calls.push({ path, init });
        const answer = await list.shift()!;
        if (typeof answer === 'string') throw new TypeError('fetch failed');
        return new Response(JSON.stringify(answer.body), { status: answer.status });
    });
}

function later(): { answer: Promise<Answer>; give: (answer: Answer) => void } {
    let give: (answer: Answer) => void = () => {};
    const answer = new Promise<Answer>(resolve => { give = resolve; });
    return { answer, give };
}

function observe() {
    const found = new QueryObserver(client, engineQuery(client));
    found.subscribe(() => {});
    return found;
}

beforeEach(async () => {
    environmentManager.setIsServer(() => false);
    vi.useFakeTimers();
    fake = fakeFetch();
    fake.manifest = running();
    client = new QueryClient();
    client.mount();
    away = askForManifest(client);
    store = new DraftStore(client);
    observer = observe();
    await tick();
});

afterEach(() => {
    client.unmount();
    client.clear();
    focusManager.setFocused(undefined);
    setToken(null);
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

test('the state follows the readings', async () => {
    expect(yamlOf(store.state)).toBe('live');
    fake.manifest = running({ generation: 5, yaml: 'next' });
    await tick(2000);
    expect(yamlOf(store.state)).toBe('next');
});

describe('edits', () => {
    test('go one at a time, each on what the one before left', async () => {
        const first = later();
        answers(first.answer, drafted('three', withReplicas(3)));
        const seen: unknown[] = [];
        void store.edit(setReplicas(2));
        void store.edit(view => {
            seen.push(view.deployments?.collector?.replicas);
            return setReplicas(3)();
        });
        await tick();
        expect(sent('/draft')).toHaveLength(1);
        expect(store.state.pending).toBe(2);
        first.give(drafted('two'));
        await tick();
        expect(seen).toEqual([2]);
        expect(sent('/draft').map(body => body.yaml)).toEqual(['live', 'two']);
        expect([yamlOf(store.state), store.state.pending]).toEqual(['three', 0]);
    });

    test('that are refused keep the value, and do not stop the next', async () => {
        const key = keyOf(LIMIT);
        answers(said(400, "edits[0]: line 1, column 7: expected ',' or ']'"), drafted('two'));
        const refused = store.edit(() => [setText(LIMIT, '[1, 2')], { key, value: '[1, 2' });
        const next = store.edit(setReplicas(2));
        await tick();
        expect([await refused, await next]).toEqual([false, true]);
        expect(store.state.refused).toEqual({
            [key]: { value: '[1, 2', detail: "line 1, column 7: expected ',' or ']'" } });
        expect(yamlOf(store.state)).toBe('two');
    });

    test('without an answer say how to send the value again', async () => {
        const key = keyOf(LIMIT);
        answers('down');
        void store.edit(() => [setText(LIMIT, '5')], { key, value: '5' });
        await tick();
        expect(store.state.refused[key]?.detail)
            .toBe('The web server does not answer. Enter the field and leave it to send it again');
        answers('down');
        void store.edit(setReplicas(2));
        await tick();
        expect(store.state.failure).toBe('The web server does not answer');
    });

    test('of what is gone are not made', async () => {
        answers(drafted('gone', viewWith(view => { delete view.deployments.collector; })));
        void store.edit(() => [{ op: 'remove', path: ['deployments', 'collector'] }]);
        void store.edit(setReplicas(3), { key: keyOf(REPLICAS), value: '3' });
        await tick();
        expect(sent('/draft')).toHaveLength(1);
        expect(store.state).toMatchObject({ pending: 0, refused: {},
            failure: 'This edit cannot be made here: the field is no longer there' });
        void store.edit(() => { throw new Error('the Route /news is no longer there'); });
        await tick();
        expect(store.state.failure)
            .toBe('This edit cannot be made here: the Route /news is no longer there');
    });

    test('of a Service that is gone do not bring it back', async () => {
        const key = keyOf(['services', 'app', 'workload']);
        answers(drafted('gone', viewWith(view => { delete view.services.app; })));
        void store.edit(() => [{ op: 'remove', path: ['services', 'app'] }]);
        void store.edit(() => [setString(['services', 'app', 'workload'], 'publisher')],
            { key, value: 'publisher' });
        await tick();
        expect(sent('/draft')).toHaveLength(1);
        expect(store.state).toMatchObject({ refused: {},
            failure: 'This edit cannot be made here: the field is no longer there' });
    });

    test('of one Route follow the new path that the one before gave it', async () => {
        const news = store.state.routes.known[1]!;
        const key = keyOf(['gateway', 'routes', news.id, 'path']);
        const at = (path: string) => viewWith(view => { view.gateway.routes![1]!.path = path; });
        answers(drafted('one', at('/one')), drafted('two', at('/two')));
        void store.edit(renameRoute(news, '/one'), { key, value: '/one' });
        void store.edit(renameRoute(news, '/two'), { key, value: '/two' });
        await tick();
        expect(sent('/draft').map(body => body.edits)).toEqual(['/one', '/two'].map(string =>
            [{ op: 'set', path: ['gateway', 'routes', 1, 'path'], string }]));
        expect(store.state).toMatchObject({ failure: null, refused: {}, draft: { yaml: 'two' } });
    });

    test('to a path in use are refused in the field, and nothing is sent', async () => {
        const news = store.state.routes.known[1]!;
        const key = keyOf(['gateway', 'routes', news.id, 'path']);
        void store.edit(renameRoute(news, '/capacity'), { key, value: '/capacity' });
        await tick();
        expect(sent('/draft')).toEqual([]);
        expect(store.state).toMatchObject({ failure: null, draft: null,
            refused: { [key]: { value: '/capacity', detail: '/capacity already exists' } } });
    });

    test('are not made while an apply is under way: it would undo them', async () => {
        answers(drafted('two'), previewed(CHANGE), ok({ generation: 5 }));
        void store.edit(setReplicas(2));
        void store.preview();
        await tick();
        fake.manifest = 'hang';
        void store.apply();
        await tick();
        expect(store.state.busy).toBe('reading');
        void store.edit(setReplicas(3));
        await tick();
        expect(sent('/draft')).toHaveLength(1);
        expect(store.state).toMatchObject({ pending: 0,
            failure: 'This edit cannot be made here: an apply is under way' });
    });

    test('that change nothing are not sent', async () => {
        void store.edit(() => []);
        await tick();
        expect(sent('/draft')).toEqual([]);
        expect(store.state).toMatchObject({ pending: 0, draft: null });
    });
});

test('discarding waits for the edit that leaving the field has just sent', async () => {
    const first = later();
    answers(first.answer);
    void store.edit(setReplicas(2));
    void store.discard();
    await tick();
    first.give(drafted('two'));
    await tick();
    expect(store.state).toMatchObject({ draft: null, pending: 0 });
    expect(viewOf(store.state)).toEqual(VIEW);
});

describe('a text', () => {
    test('is checked once the typing stops, and only the last one', async () => {
        answers(ok({ yaml: 'ab', view: withReplicas(2) }));
        store.type('a');
        await tick(300);
        store.type('ab');
        await tick(399);
        expect(sent('/draft')).toEqual([]);
        await tick(1);
        expect(sent('/draft')).toEqual([{ yaml: 'ab' }]);
        expect(store.state.draft?.view).toEqual(withReplicas(2));
    });

    test('without an answer it is checked again at the next reading', async () => {
        answers(said(503, 'later'));
        store.type('new');
        await tick(400);
        expect(store.state.draft).toMatchObject({ yaml: 'new', error: 'later', unchecked: true });
        answers(drafted('new'));
        await tick(2000);
        expect(store.state.draft).toMatchObject({ yaml: 'new', error: null, unchecked: false });
    });

    test('that is wrong is not checked again', async () => {
        answers(said(400, 'line 1'));
        store.type('bad');
        await tick(400);
        await tick(6000);
        expect(sent('/draft')).toHaveLength(1);
        expect(store.state.draft?.error).toBe('line 1');
    });

    test('is not typed over an edit that is on its way', async () => {
        const first = later();
        answers(first.answer);
        void store.edit(setReplicas(2));
        store.type('mine');
        expect(store.state.draft).toBeNull();
        first.give(drafted('two'));
        await tick();
        expect(yamlOf(store.state)).toBe('two');
    });

    test('discarded before it was checked is left alone', async () => {
        store.type('new');
        await store.discard();
        await tick(1000);
        expect(sent('/draft')).toEqual([]);
    });
});

describe('preview and apply', () => {
    const makeDraft = async (...changes: object[]) => {
        answers(drafted('two'), previewed(...changes));
        void store.edit(setReplicas(2));
        void store.preview();
        await tick();
    };

    test('a preview waits for the edits, and pressing twice asks once', async () => {
        const first = later();
        answers(first.answer, previewed(CHANGE));
        void store.edit(setReplicas(2));
        void store.preview();
        void store.preview();
        await tick();
        expect(sent('/preview')).toEqual([]);
        first.give(drafted('two'));
        await tick();
        expect(sent('/preview')).toEqual([
            { yaml: 'two', expected_generation: 4, expected_instance: 'one' }]);
        expect(isPreviewed(store.state)).toBe(true);
    });

    test('an apply sends what was previewed, and is read back at once', async () => {
        await makeDraft(CHANGE);
        answers(ok({ generation: 5 }));
        fake.manifest = running({ generation: 5, yaml: 'read', view: withReplicas(2) });
        void store.apply();
        await tick();
        expect(sent('/apply')).toEqual([{
            yaml: 'two', expected_generation: 4, expected_instance: 'one',
            expected_jobs: VERSIONS, prune: false }]);
        expect(store.state).toMatchObject(
            { busy: null, draft: null, applied: true, previous: 'live' });
        expect(yamlOf(store.state)).toBe('read');
    });

    test('an edit on its way is not applied unseen', async () => {
        await makeDraft(CHANGE);
        answers(drafted('three', withReplicas(3)));
        void store.edit(setReplicas(3));
        void store.apply();
        await tick();
        expect(sent('/apply')).toEqual([]);
        expect(yamlOf(store.state)).toBe('three');
    });

    test('removals are applied only once confirmed', async () => {
        await makeDraft(REMOVAL);
        void store.apply();
        await tick();
        expect(sent('/apply')).toEqual([]);
        store.dispatch({ type: 'confirmed', on: true });
        answers(ok({ generation: 5 }));
        void store.apply();
        await tick();
        expect(sent('/apply')).toMatchObject([{ prune: true }]);
    });

    test('nothing is read while the orchestrator is at it', async () => {
        await makeDraft(CHANGE);
        const slow = later();
        answers(slow.answer);
        void store.apply();
        await tick();
        const before = fake.calls.length;
        await tick(29_000);
        expect(fake.calls).toHaveLength(before);
        expect(store.state.busy).toBe('apply');
        slow.give(ok({ generation: 5 }));
        fake.manifest = running({ generation: 5 });
        await tick();
        expect(store.state.busy).toBeNull();
    });

    test('the applied state is read back also when the page is left', async () => {
        await makeDraft(CHANGE);
        const slow = later();
        answers(slow.answer);
        void store.apply();
        away();
        slow.give(ok({ generation: 5 }));
        fake.manifest = running({ generation: 5 });
        await tick();
        expect(store.state).toMatchObject({ busy: null, live: { generation: 5 } });
        const read = fake.paths().filter(path => path === '/api/manifest').length;
        await tick(4000);
        expect(fake.paths().filter(path => path === '/api/manifest')).toHaveLength(read);
    });

    test('until it can be read back the page waits, unless it is refused', async () => {
        await makeDraft(CHANGE);
        answers(ok({ generation: 5 }));
        fake.manifest = said(503, 'no answer');
        void store.apply();
        await tick();
        expect(store.state.busy).toBe('reading');
        fake.manifest = said(403, 'not allowed');
        await tick(4000);
        expect(store.state).toMatchObject({ busy: null, draft: { yaml: 'two' } });
    });

    test.each<[Answer, string]>([
        [said(409, 'the generation is 5, not 4'),
            'Something else changed the orchestrator (the generation is 5, not 4). Preview again.'],
        [said(409, 'the orchestrator was started again: the instance is two, not one'),
            'The orchestrator was started again. Preview again.'],
        [said(409, 'these Jobs were created, changed or removed meanwhile: a, b; try again'),
            'Something else created, changed or removed Jobs of your draft (a, b). Preview again.'],
        [said(504, 'No answer within 30 s: the changes may have been applied'),
            'No answer within 30 s: the changes may have been applied. '
            + 'The page shows the actual state as soon as it answers.'],
        ['down', 'The web server does not answer: the changes may have been applied. '
            + 'The page shows the actual state as soon as it answers.'],
        [said(400, 'deployments.collector: no'), 'deployments.collector: no'],
    ])('an apply that fails says why and keeps the draft (%#)', async (answer, text) => {
        await makeDraft(CHANGE);
        answers(answer);
        void store.apply();
        await tick();
        expect(store.state).toMatchObject({ busy: null, stopped: text, draft: { yaml: 'two' },
            previewed: null });
    });

    test('a preview without an answer in time is no apply', async () => {
        await makeDraft(CHANGE);
        answers(drafted('three', withReplicas(3)), said(503, 'No answer within 30 s'));
        void store.edit(setReplicas(3));
        void store.preview();
        await tick();
        expect(store.state).toMatchObject({ stopped: 'No answer within 30 s', busy: null });
    });
});

test('the previous version comes back as a draft, and takes the place of none', async () => {
    answers(drafted('two'), previewed(CHANGE), ok({ generation: 5 }));
    void store.edit(setReplicas(2));
    void store.preview();
    await tick();
    fake.manifest = running({ generation: 5, yaml: 'read', view: withReplicas(2) });
    void store.apply();
    await tick();
    answers(drafted('three', withReplicas(3)));
    void store.edit(setReplicas(3));
    void store.loadPrevious();
    await tick();
    expect(yamlOf(store.state)).toBe('three');
    await store.discard();
    answers(drafted('live', VIEW));
    void store.loadPrevious();
    await tick();
    expect(store.state.draft).toMatchObject({ yaml: 'live', view: VIEW });
});

describe('a refused token', () => {
    test('is asked for again, sent no more, and the draft is still there', async () => {
        answers(drafted('two'), wrongToken);
        void store.edit(setReplicas(2));
        await tick();
        const key = keyOf(LIMIT);
        void store.edit(() => [setText(LIMIT, '5')], { key, value: '5' });
        await tick();
        expect(engineError(client, observer.getCurrentResult())).toMatchObject({ kind: 'locked' });
        const before = fake.calls.length;
        void store.edit(setReplicas(3));
        await tick(10_000);
        expect(fake.calls).toHaveLength(before);
        expect(store.state).toMatchObject({ draft: { yaml: 'two' }, pending: 0,
            refused: { [key]: { value: '5' } } });
        expect(client.getQueryState(ENGINE_KEY)?.fetchStatus).toBe('idle');
    });

    test('that no header can hold is never sent', async () => {
        setToken('abc’');
        const before = fake.calls.length;
        void store.edit(setReplicas(2));
        await tick();
        expect(fake.calls).toHaveLength(before);
        expect(store.state.failure).toBe('The token has a character that cannot be sent');
    });
});

test('what is drawn is what there is, unless it is held or an answer is awaited', async () => {
    expect(store.isDrawn).toBe(true);
    store.hold();
    expect(store.isDrawn).toBe(true);
    answers(drafted('two'));
    void store.edit(setReplicas(2));
    expect(store.isDrawn).toBe(false);
    await tick();
    expect(store.isDrawn).toBe(false);
    store.release();
    expect(store.isDrawn).toBe(true);
});

test('what is drawn stands still under the pointer, and the state does not', async () => {
    const drawn = store.shown();
    const told = vi.fn();
    store.subscribe(told);
    store.hold();
    answers(drafted('two'));
    void store.edit(setReplicas(2));
    await tick();
    expect(store.shown()).toBe(drawn);
    expect(told).not.toHaveBeenCalled();
    expect(yamlOf(store.state)).toBe('two');
    store.release();
    expect(yamlOf(store.shown())).toBe('two');
    expect(told).toHaveBeenCalledTimes(1);
});

test('a press that never ends holds what is drawn for a few seconds only', async () => {
    store.hold();
    answers(drafted('two'));
    void store.edit(setReplicas(2));
    await tick(1000);
    expect(yamlOf(store.shown())).toBe('live');
    await tick(3000);
    expect(yamlOf(store.shown())).toBe('two');
    // One that begins later has its own few seconds.
    store.hold();
    store.release();
    await tick(2000);
    store.hold();
    await tick(2000);
    answers(drafted('three', withReplicas(3)));
    void store.edit(setReplicas(3));
    await tick(500);
    expect(yamlOf(store.shown())).toBe('two');
});

test('what the person types or ticks is drawn at once, or the browser would put it back', () => {
    store.hold();
    store.type('mine');
    expect(yamlOf(store.shown())).toBe('mine');
    store.hold();
    store.dispatch({ type: 'adding', key: 'map', values: ['c'] });
    expect(store.shown().adding).toEqual({ map: ['c'] });
    store.hold();
    store.dispatch({ type: 'overridden', key: keyOf(REPLICAS), on: true });
    expect(store.shown().overriding).toEqual([keyOf(REPLICAS)]);
});

describe('a Job of the program', () => {
    // The recorded engine has it.
    const JOB = 'nightly-report';
    const taken = (job = named(JOB)) => viewWith(view => { view.jobs = { [JOB]: job.view }; });
    const read = ({ agents, ...job } = named(JOB), instance = 'one') =>
        running({ agents, instance, job } as Partial<ManifestState>);
    const asked = () => fake.calls.filter(({ path }) => path.startsWith('/api/manifest?job='))
        .map(({ path }) => path);
    const PATH = ['jobs', JOB];

    test('is read by Edit and put in the draft as it is', async () => {
        fake.jobs[JOB] = read();
        answers(drafted('two', taken()));
        const done = store.openJob(JOB);
        expect(store.state.opening).toEqual({ [JOB]: {} });
        await tick();
        expect(await done).toBe(true);
        expect(asked()).toEqual([`/api/manifest?job=${JOB}`]);
        expect(sent('/draft')).toEqual([{ yaml: 'live', edits: [
            { op: 'set', path: [...PATH, 'agent'], string: 'Export' },
            // With their types: 10.0 is no 10, and this 5 is a text.
            { op: 'set', path: [...PATH, 'config', 'ratio'], text: '10.0' },
            { op: 'set', path: [...PATH, 'config', 'url'], string: '5' },
            { op: 'set', path: [...PATH, 'configRefs', 'source', 'configMap'], string: 'site' },
            { op: 'set', path: [...PATH, 'configRefs', 'source', 'key'], string: 'limit' },
            { op: 'set', path: [...PATH, 'maxAttempts'], text: '2' },
            { op: 'set', path: [...PATH, 'start'], string: 'manual' },
        ] }]);
        expect(store.state).toMatchObject({ opening: {}, draft: { yaml: 'two' } });
        expect(baseOf(store.state).view.jobs).toEqual({ [JOB]: named(JOB).view });
        // It is not asked for again by what is read next.
        await tick(4000);
        expect(asked()).toHaveLength(1);
    });

    test('takes any name', async () => {
        fake.jobs['a/b c?'] = read(named('a/b c?'));
        answers(drafted('two', viewWith(view => { view.jobs = { 'a/b c?': {} }; })));
        void store.openJob('a/b c?');
        await tick();
        expect(asked()).toEqual(['/api/manifest?job=a%2Fb%20c%3F']);
        expect(store.state.draft?.yaml).toBe('two');
    });

    test.each<[Answer, string]>([
        [said(404, "Unknown Job 'nightly-report'"), "Unknown Job 'nightly-report'"],
        ['down', 'The web server does not answer'],
    ])('without an answer says why and changes nothing (%#)', async (answer, detail) => {
        fake.jobs[JOB] = answer;
        const done = store.openJob(JOB);
        await tick();
        expect(await done).toBe(false);
        expect(store.state).toMatchObject(
            { opening: { [JOB]: { failed: detail } }, draft: null, failure: null });
        await tick(4000);
        expect(asked()).toHaveLength(1);
        // Pressed again it is asked for again.
        fake.jobs[JOB] = read();
        answers(drafted('two', taken()));
        void store.openJob(JOB);
        await tick();
        expect(store.state).toMatchObject({ opening: {}, draft: { yaml: 'two' } });
    });

    test('is asked for once, however many times Edit is pressed', async () => {
        fake.jobs[JOB] = 'hang';
        void store.openJob(JOB);
        expect(await store.openJob(JOB)).toBe(false);
        await tick();
        expect(asked()).toHaveLength(1);
        expect(store.state.opening).toEqual({ [JOB]: {} });
    });

    test('of another orchestrator than the one on the page is not taken', async () => {
        fake.jobs[JOB] = read(named(JOB), 'two');
        void store.openJob(JOB);
        await tick();
        expect(sent('/draft')).toEqual([]);
        expect(store.state).toMatchObject({ opened: {}, opening: { [JOB]: {
            failed: 'The orchestrator was started again. Press Manage here again.' } } });
    });

    test('discarded while it was read does not come', async () => {
        answers(drafted('two'));
        void store.edit(setReplicas(2));
        await tick();
        fake.jobs[JOB] = read();
        const opened = store.openJob(JOB);
        store.dispatch({ type: 'discarded' });
        await tick();
        expect(await opened).toBe(false);
        expect(store.state).toMatchObject({ draft: null, opened: {}, opening: {} });
    });

    test('is read too when the YAML names it, once', async () => {
        fake.jobs[JOB] = read();
        answers(ok({ yaml: 'mine', view: taken() }));
        store.type('mine');
        await tick(400);
        expect(baseOf(store.state).code_only).toEqual(named(JOB).code_only);
        expect(sent('/draft')).toEqual([{ yaml: 'mine' }]);
        await tick(4000);
        expect(asked()).toHaveLength(1);
        // A key more, and until it is checked the draft cannot be read.
        answers(ok({ yaml: 'mine!', view: taken() }));
        store.type('mine!');
        await tick(4000);
        expect(asked()).toHaveLength(1);
    });

    test('that cannot be read is not asked for at each reading', async () => {
        fake.jobs[JOB] = said(503, 'later');
        answers(ok({ yaml: 'mine', view: taken() }));
        store.type('mine');
        await tick(8000);
        expect(asked()).toHaveLength(1);
    });

    test('is not asked for when the draft adds it', async () => {
        answers(ok({ yaml: 'mine', view: viewWith(view => { view.jobs = { extra: {} }; }) }));
        store.type('mine');
        await tick(4000);
        expect(asked()).toEqual([]);
        expect(store.state.opening).toEqual({});
    });

    test('is read again when the preview found another version', async () => {
        fake.jobs[JOB] = read();
        const withVersion = (version: string | null) =>
            ok({ generation: 4, dry_run: true, changes: [], jobs: { [JOB]: version } });
        answers(drafted('two', taken()), withVersion('n.1'), withVersion('n.2'), withVersion(null));
        void store.openJob(JOB);
        await tick();
        void store.preview();
        await tick();
        expect(asked()).toHaveLength(1);
        const now = named(JOB, { version: 'n.2', view: { agent: 'Export', maxAttempts: 7 } });
        fake.jobs[JOB] = read(now);
        void store.preview();
        await tick();
        expect(asked()).toHaveLength(2);
        expect(baseOf(store.state).view.jobs![JOB]!.maxAttempts).toBe(7);
        // The program has removed it: the draft adds it. The engine as last read had it.
        fake.jobs[JOB] = said(404, 'Unknown Job');
        void store.preview();
        await tick(4000);
        expect(baseOf(store.state)).toBe(store.state.live);
        expect(asked()).toHaveLength(3);
    });

    test('goes on through an apply, until the state that has it is read', async () => {
        fake.jobs[JOB] = read();
        answers(drafted('two', taken()), ok({
            generation: 4, dry_run: true, jobs: { [JOB]: 'n.1' },
            changes: [{ kind: 'job', name: JOB, action: 'update', detail: '' }],
        }), ok({ generation: 5 }));
        void store.openJob(JOB);
        await tick();
        void store.preview();
        await tick();
        fake.manifest = 'hang';
        void store.apply();
        await tick();
        expect(store.state.busy).toBe('reading');
        expect(baseOf(store.state).code_only).toEqual(named(JOB).code_only);
    });

    test('removed with a run still open is known by the page as gone', async () => {
        const report = (name: string) => codeJobs(store.state,
            client.getQueryData<EngineState>(ENGINE_KEY)!.workloads).map(item => item.name)
            .includes(name);
        expect(report(JOB)).toBe(true);
        fake.manifest = running({ generation: 5, view: taken() });
        await tick(2000);
        fake.manifest = running({ generation: 6 });
        await tick(2000);
        expect(report(JOB)).toBe(false);
    });

    test('does not come over a text that is being written', async () => {
        fake.jobs[JOB] = read();
        const done = store.openJob(JOB);
        store.type('mine');
        await tick();
        expect(await done).toBe(false);
        expect(sent('/draft')).toEqual([]);
        expect(store.state).toMatchObject({ draft: { yaml: 'mine' }, failure: null, opening: {
            [JOB]: { failed: 'The YAML was being written. Press Manage here again.' } } });
    });

    test('says that an apply came before it', async () => {
        answers(drafted('two'), previewed(CHANGE), ok({ generation: 5 }));
        void store.edit(setReplicas(2));
        void store.preview();
        await tick();
        fake.jobs[JOB] = read();
        fake.manifest = 'hang';
        void store.apply();
        const done = store.openJob(JOB);
        await tick();
        expect(await done).toBe(false);
        expect(store.state.opening).toEqual(
            { [JOB]: { failed: 'An apply was under way. Press Manage here again.' } });
    });

    test('is read one at a time, however many the YAML names', async () => {
        const [first, second] = [JOB, 'cleanup'];
        fake.jobs[first!] = 'hang';
        fake.jobs[second!] = read(named(second!));
        answers(ok({ yaml: 'mine', view: viewWith(view => {
            view.jobs = { [first!]: {}, [second!]: {} };
        }) }));
        store.type('mine');
        await tick(1000);
        expect(asked()).toHaveLength(1);
        await tick(12_000);
        expect(asked()).toHaveLength(2);
        expect(Object.keys(store.state.opened)).toEqual([second]);
    });

    test('called __proto__ is not asked for without end', () => {
        const name = '__proto__';
        store.dispatch({ type: 'opening', name });
        store.dispatch({ type: 'unopened', name, detail: 'no' });
        expect(Object.entries(store.state.opening)).toEqual([[name, { failed: 'no' }]]);
    });
});
