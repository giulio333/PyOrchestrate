import { describe, expect, test } from 'vitest';
import type { ManifestChange } from '../../api/types';
import {
    canApply, canDiscard, canPreview, type DraftAction, type DraftState, isEditing, isPreviewed,
    reduce, START, viewOf, yamlOf,
} from './draft';
import { manifest, VIEW, viewWith } from './fake';
import { keyOf } from './fields';

const LIMIT = keyOf(['configMaps', 'site', 'limit']);
const INTERVAL = keyOf(['deployments', 'collector', 'config', 'interval']);
const TWO = viewWith(view => { view.deployments.collector!.replicas = 2; });
const UPDATE: ManifestChange =
    { kind: 'deployment', name: 'collector', action: 'update', detail: 'replicas 1 -> 2' };
const REMOVAL: ManifestChange = { kind: 'route', name: '/news', action: 'delete', detail: '' };

const after = (state: DraftState, ...actions: DraftAction[]) => actions.reduce(reduce, state);
const received = (live = manifest(), asked = 1): DraftAction => ({ type: 'received', live, asked });
const LIVE = after(START, received());
const sent: DraftAction = { type: 'sent' };
const edited = (yaml = 'two', view = TWO, key?: string): DraftAction =>
    ({ type: 'edited', yaml, view, key });
const DRAFT = after(LIVE, sent, edited());
const previewed = (changes = [UPDATE], state = DRAFT): DraftAction => ({
    type: 'previewed', yaml: yamlOf(state), instance: 'one', generation: 4, changes });
const PREVIEWED = after(DRAFT, { type: 'submitted', what: 'preview' }, previewed());
const elsewhere = manifest({ generation: 5, yaml: 'three', view: viewWith(
    view => { view.deployments.collector!.replicas = 3; }) });

describe('a reading', () => {
    test('is followed without a draft, and nothing is said', () => {
        const state = after(LIVE, received(elsewhere));
        expect(yamlOf(state)).toBe('three');
        expect(state.elsewhere).toEqual([]);
    });

    test('of the same generation changes nothing, unless something else is allowed', () => {
        expect(after(LIVE, received(manifest({ view: structuredClone(VIEW) })))).toBe(LIVE);
        expect(after(LIVE, received(manifest({ can_apply: false, read_only: 'no' }))).live)
            .toMatchObject({ can_apply: false, read_only: 'no' });
    });

    test('leaves a draft as it is, says what changed and asks for another preview', () => {
        const state = after(PREVIEWED, received(elsewhere));
        expect(yamlOf(state)).toBe('two');
        expect(state.elsewhere).toEqual(['deployments.collector.replicas, from 1 to 3']);
        expect(isPreviewed(state)).toBe(false);
        expect(canApply(state)).toBe(false);
        expect(canPreview(state)).toBe(true);
    });

    test('of another orchestrator at the same generation cancels the preview too', () => {
        const state = after(PREVIEWED, received(manifest({ instance: 'other' })));
        expect(isPreviewed(state)).toBe(false);
        expect(yamlOf(state)).toBe('two');
        expect(state.elsewhere).toEqual(
            ['The orchestrator was started again']);
    });

    test('that differs only in what is set in code says so', () => {
        const state = after(DRAFT, received(manifest({ generation: 5 })));
        expect(state.elsewhere).toEqual(['Settings made in code']);
    });

    test('is told while a value is typed, a value is refused or an edit is unanswered', () => {
        const typing: DraftAction = { type: 'typing', key: LIMIT, on: true };
        const refusal: DraftAction = { type: 'failed', key: LIMIT, value: '[', detail: 'no' };
        for (const actions of [[typing], [sent], [sent, refusal]]) {
            const state = after(LIVE, ...actions, received(elsewhere));
            expect(state.elsewhere).toHaveLength(1);
            expect(yamlOf(state)).toBe('three');
        }
    });

    test('of what the draft asked for ends the draft', () => {
        const same = manifest({ generation: 5, yaml: 'written differently', view: TWO });
        const state = after(DRAFT, received(same));
        expect(state.draft).toBeNull();
        expect(state.elsewhere).toEqual([]);
        // Not while something else is on its way, or refused.
        expect(after(DRAFT, sent, received(same)).draft).not.toBeNull();
    });

    test('asked before an apply ended is out of date', () => {
        const applied = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'applied', at: 10 });
        expect(after(applied, received(manifest(), 9))).toBe(applied);
        const failed = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'stopped', what: 'apply', detail: 'late', at: 10 });
        expect(after(failed, received(elsewhere, 9))).toBe(failed);
        expect(after(failed, received(elsewhere, 10)).live).toBe(elsewhere);
    });

    test('is not looked at while a preview or an apply is under way', () => {
        for (const what of ['preview', 'apply'] as const) {
            const state = after(PREVIEWED, { type: 'submitted', what });
            expect(after(state, received(elsewhere))).toBe(state);
        }
    });

    test('drops a refused value whose field is gone, and keeps the others', () => {
        const state = after(LIVE, sent, { type: 'failed', key: LIMIT, value: '[', detail: 'a' },
            sent, { type: 'failed', key: INTERVAL, value: '{', detail: 'b' });
        const without = manifest({ generation: 5, view: viewWith(
            view => { delete view.configMaps.site!.limit; }) });
        expect(Object.keys(after(state, received(without)).refused)).toEqual([INTERVAL]);
    });
});

describe('an edit', () => {
    test('is made on the view the one before it left', () => {
        const three = viewWith(view => { view.deployments.collector!.replicas = 3; });
        const state = after(LIVE, sent, sent);
        expect(viewOf(state)).toBe(VIEW);
        const first = after(state, edited());
        expect([yamlOf(first), viewOf(first), first.pending]).toEqual(['two', TWO, 1]);
        const second = after(first, edited('three', three));
        expect([yamlOf(second), viewOf(second), second.pending]).toEqual(['three', three, 0]);
        expect(second.answered).toBe(first.answered + 1);
    });

    test('back where it started leaves no draft, however the YAML is written', () => {
        const state = after(DRAFT, received(elsewhere), sent,
            edited('other words', elsewhere.view));
        expect(state.draft).toBeNull();
        expect(state.elsewhere).toEqual([]);
        expect(yamlOf(state)).toBe('three');
    });

    test('that is refused keeps the value and the reason, and stops the preview', () => {
        const state = after(DRAFT, sent, { type: 'failed', key: LIMIT, value: '[1', detail: 'open' });
        expect(state.refused).toEqual({ [LIMIT]: { value: '[1', detail: 'open' } });
        expect(state.draft).toBe(DRAFT.draft);
        expect(canPreview(state)).toBe(false);
        const accepted = after(state, sent, edited('four', TWO, LIMIT));
        expect(accepted.refused).toEqual({});
        expect(canPreview(accepted)).toBe(true);
    });

    test('that is refused after a preview stops the apply too', () => {
        const state = after(PREVIEWED, sent, { type: 'failed', key: LIMIT, value: '[1', detail: 'open' });
        expect(canApply(state)).toBe(false);
    });

    test('without a field, such as a removal, says its reason and stops nothing', () => {
        const state = after(DRAFT, sent, { type: 'failed', detail: 'no answer' });
        expect(state.failure).toBe('no answer');
        expect(state.refused).toEqual({});
        expect(canPreview(state)).toBe(true);
        expect(after(state, sent, edited()).failure).toBeNull();
    });

    test('that a wrong token stopped does not touch the draft', () => {
        const state = after(PREVIEWED, sent,
            { type: 'failed', key: LIMIT, value: '12', detail: 'Invalid authentication token' });
        expect(state.draft).toBe(PREVIEWED.draft);
        expect(state.refused[LIMIT]?.value).toBe('12');
        const failed = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'stopped', what: 'apply', detail: 'Invalid authentication token', at: 10 });
        expect(failed.draft).toBe(PREVIEWED.draft);
    });

    test('takes the preview and its confirmation back', () => {
        const removal = after(DRAFT, previewed([REMOVAL]), { type: 'confirmed', on: true });
        expect(canApply(removal)).toBe(true);
        const three = after(removal, sent, edited('three', TWO));
        expect(canApply(three)).toBe(false);
        // Also when the text is again what was previewed.
        const again = after(three, sent, edited());
        expect(isPreviewed(again)).toBe(true);
        expect(again.confirmed).toBe(false);
    });

    test('removes what is refused with the field it was in', () => {
        const state = after(DRAFT, sent, { type: 'failed', key: INTERVAL, value: '[', detail: 'a' });
        const without = viewWith(view => { delete view.deployments.collector; });
        expect(after(state, sent, edited('gone', without)).refused).toEqual({});
    });
});

describe('a value being typed', () => {
    const typing = (on: boolean, key = LIMIT): DraftAction => ({ type: 'typing', key, on });

    test('is no draft yet', () => {
        const state = after(LIVE, typing(true));
        expect(isEditing(state)).toBe(true);
        expect(canDiscard(state)).toBe(false);
    });

    test('left as it was, the page follows again and the notice goes', () => {
        const told = after(LIVE, typing(true), received(elsewhere));
        expect(told.elsewhere).toHaveLength(1);
        const left = after(told, typing(false));
        expect(left.elsewhere).toEqual([]);
        expect(isEditing(left)).toBe(false);
    });

    test('sent, the notice stays, and with a draft too', () => {
        const told = after(LIVE, typing(true), received(elsewhere));
        expect(after(told, { type: 'sent', key: LIMIT }).elsewhere).toHaveLength(1);
        const draft = after(DRAFT, typing(true), received(elsewhere), typing(false));
        expect(draft.elsewhere).toHaveLength(1);
    });

    test('is ended only by its own field', () => {
        expect(after(LIVE, typing(true), typing(false, INTERVAL)).typing).toBe(LIMIT);
    });
});

describe('a text', () => {
    const checked = (yaml: string, more: object): DraftAction =>
        ({ type: 'checked', yaml, view: null, error: null, unchecked: false, ...more });

    test('is not previewed before it has been checked', () => {
        const state = after(LIVE, { type: 'typed', yaml: 'new' });
        expect(yamlOf(state)).toBe('new');
        expect(canPreview(state)).toBe(false);
        expect(canPreview(after(state, checked('new', { view: TWO })))).toBe(true);
    });

    test('that is wrong is kept, with the reason', () => {
        const state = after(LIVE, { type: 'typed', yaml: 'bad' }, checked('bad', { error: 'line 1' }));
        expect(state.draft).toEqual({ yaml: 'bad', view: null, error: 'line 1', unchecked: false });
        expect(canPreview(state)).toBe(false);
    });

    test('that got no answer is still to be checked', () => {
        const state = after(LIVE, { type: 'typed', yaml: 'new' },
            checked('new', { error: 'No answer', unchecked: true }));
        expect(state.draft).toMatchObject({ yaml: 'new', unchecked: true });
        const again = after(state, { type: 'checking' });
        expect(again.draft).toMatchObject({ yaml: 'new', error: 'No answer', unchecked: false });
        expect(after(again, checked('new', { view: TWO })).draft)
            .toEqual({ yaml: 'new', view: TWO, error: null, unchecked: false });
    });

    test('does not mind the answer about an older one', () => {
        const state = after(LIVE, { type: 'typed', yaml: 'a' }, { type: 'typed', yaml: 'ab' });
        expect(after(state, checked('a', { error: 'line 1' }))).toBe(state);
        expect(after(LIVE, checked('a', { view: TWO }))).toBe(LIVE);
    });

    test('that someone else has applied meanwhile is no draft', () => {
        const state = after(LIVE, { type: 'typed', yaml: 'three' }, received(elsewhere));
        expect(state.draft).not.toBeNull();
        const same = after(state, checked('three', { view: elsewhere.view }));
        expect(same).toMatchObject({ draft: null, elsewhere: [] });
    });

    test('typed back to what runs is no draft', () => {
        expect(after(DRAFT, { type: 'typed', yaml: 'live' }).draft).toBeNull();
    });
});

describe('preview and apply', () => {
    test('a preview may be asked for without a draft, and changes nothing', () => {
        expect(canPreview(LIVE)).toBe(true);
        const state = after(LIVE, previewed([], LIVE));
        expect(isPreviewed(state)).toBe(true);
        expect(canApply(state)).toBe(false);
    });

    test('read only, neither is possible', () => {
        const only = manifest({ can_apply: false, read_only: 'no' });
        expect(canPreview(after(START, received(only)))).toBe(false);
        expect(canApply(after(PREVIEWED, received(only)))).toBe(false);
    });

    test('removals need a confirmation, which each preview asks for again', () => {
        const state = after(DRAFT, previewed([UPDATE, REMOVAL]));
        expect(canApply(state)).toBe(false);
        const confirmed = after(state, { type: 'confirmed', on: true });
        expect(canApply(confirmed)).toBe(true);
        expect(canApply(after(confirmed, previewed([UPDATE, REMOVAL])))).toBe(false);
    });

    test('a preview clears what was said of changes elsewhere', () => {
        const told = after(DRAFT, received(elsewhere));
        const state = after(told, { type: 'previewed', yaml: 'two', instance: 'one', generation: 5,
            changes: [UPDATE] });
        expect(state.elsewhere).toEqual([]);
        expect(canApply(state)).toBe(true);
    });

    test('one that fails keeps the draft and says why', () => {
        const state = after(DRAFT, { type: 'submitted', what: 'preview' },
            { type: 'stopped', what: 'preview', detail: 'no', at: 10 });
        expect(state).toMatchObject({ draft: DRAFT.draft, busy: null, stopped: 'no', epoch: 0 });
    });

    test('after an apply nothing can be edited until the new state is read', () => {
        const applied = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'applied', at: 10 });
        expect(applied).toMatchObject({ busy: 'reading', applied: true, previous: 'live' });
        // Until then the form shows what was applied, not what was there before.
        expect(viewOf(applied)).toBe(TWO);
        const next = manifest({ generation: 5, yaml: 'read', view: TWO });
        const read = after(applied, received(next, 11));
        expect(read).toMatchObject({ busy: null, draft: null, applied: true, elsewhere: [] });
        expect(yamlOf(read)).toBe('read');
        // Something else changes it later: "Applied" would no longer be the news.
        expect(after(read, received(manifest({ generation: 6 }), 12)).applied).toBe(false);
    });

    test('what was applied to one that was started again meanwhile is a draft again', () => {
        const applied = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'applied', at: 10 });
        const again = after(applied, received(manifest({ instance: 'other' }), 11));
        expect(again).toMatchObject({ busy: null, applied: false, draft: PREVIEWED.draft,
            elsewhere: ['The orchestrator was started again'] });
        // Unless it has it all the same.
        const same = after(applied, received(manifest({ instance: 'other', view: TWO }), 11));
        expect(same).toMatchObject({ busy: null, draft: null, elsewhere: [] });
    });

    test('a state that can no longer be read lets the page go', () => {
        const applied = after(PREVIEWED, { type: 'submitted', what: 'apply' },
            { type: 'applied', at: 10 });
        const state = after(applied, { type: 'unread' });
        expect(state).toMatchObject({ busy: null, draft: PREVIEWED.draft });
        expect(after(LIVE, { type: 'unread' })).toBe(LIVE);
    });
});

test('discarding forgets the draft, what was refused and what was taken over', () => {
    const state = after(PREVIEWED, received(elsewhere),
        sent, { type: 'failed', key: LIMIT, value: '[', detail: 'a' },
        { type: 'overridden', key: INTERVAL, on: true },
        { type: 'adding', key: 'map', values: ['colors'] });
    expect(canDiscard(state)).toBe(true);
    const gone = after(state, { type: 'discarded' });
    expect(gone).toMatchObject({ draft: null, previewed: null, refused: {}, overriding: [],
        elsewhere: [], failure: null, stopped: null });
    expect(canDiscard(gone)).toBe(false);
    // What is written to add something is no part of the draft.
    expect(gone.adding).toEqual({ map: ['colors'] });
});

test('a value taken over from the code can be given back', () => {
    const taken = after(LIVE, { type: 'overridden', key: INTERVAL, on: true },
        sent, { type: 'failed', key: INTERVAL, value: '[', detail: 'a' });
    expect(canDiscard(taken)).toBe(true);
    const back = after(taken, { type: 'overridden', key: INTERVAL, on: false });
    expect(back).toMatchObject({ overriding: [], refused: {} });
});
