// The state of the page that edits the running configuration. The draft is YAML text:
// nothing here turns a number into one of JavaScript.
import type { ManifestChange, ManifestState, ManifestView } from '../../api/types';
import { compare, differences } from './edits';
import { exists } from './fields';

const LINES_KEPT = 20;

export interface Draft {
    yaml: string;
    /** null until the text has been checked, and when it is wrong. */
    view: ManifestView | null;
    error: string | null;
    /** The text got no answer: it is to be checked again. */
    unchecked: boolean;
}

interface Preview {
    yaml: string; instance: string; generation: number; changes: ManifestChange[];
}

export interface DraftState {
    /** The last configuration read. */
    live: ManifestState | null;
    draft: Draft | null;
    /** What an apply would do, on this text and this state only. */
    previewed: Preview | null;
    /** The YAML that the last apply replaced. */
    previous: string | null;
    /** By field, what the server would not take. It stays where it was typed. */
    refused: Record<string, { value: string; detail: string }>;
    /** What changed while something was being edited. */
    elsewhere: string[];
    /** `reading`: applied, and the new state has not been read back yet. */
    busy: 'preview' | 'apply' | 'reading' | null;
    /** Edits sent and not answered yet, and how many have been answered so far. */
    pending: number;
    answered: number;
    /** When the last apply ended: a reading asked before is out of date. */
    epoch: number;
    /** The field that holds something not sent yet. */
    typing: string | null;
    /** Fields set in code that are given a value here. */
    overriding: string[];
    /** The removals of this preview are confirmed. */
    confirmed: boolean;
    applied: boolean;
    /** Why an edit without a field, such as a removal, was not made. */
    failure: string | null;
    /** Why the last preview or apply was not made. */
    stopped: string | null;
    /** What is written in the forms that add something. */
    adding: Record<string, string[]>;
}

export const START: DraftState = {
    live: null, draft: null, previewed: null, previous: null, refused: {}, elsewhere: [],
    busy: null, pending: 0, answered: 0, epoch: 0, typing: null, overriding: [],
    confirmed: false, applied: false, failure: null, stopped: null, adding: {},
};

interface Payloads {
    received: { live: ManifestState; asked: number };
    /** The new state cannot be read back: the server refuses to give it. */
    unread: object;
    typing: { key: string; on: boolean };
    sent: { key?: string };
    edited: { yaml: string; view: ManifestView; key?: string };
    /** An edit that had nothing to change. */
    unneeded: object;
    failed: { detail: string; key?: string; value?: string };
    forgotten: { key: string };
    typed: { yaml: string };
    checking: object;
    checked: Draft;
    discarded: object;
    overridden: { key: string; on: boolean };
    adding: { key: string; values: string[] };
    submitted: { what: 'preview' | 'apply' };
    previewed: Preview;
    confirmed: { on: boolean };
    applied: { at: number };
    stopped: { what: 'preview' | 'apply'; detail: string; at: number };
}
export type DraftAction = { [K in keyof Payloads]: { type: K } & Payloads[K] }[keyof Payloads];

export const yamlOf = ({ draft, live }: DraftState) => draft?.yaml ?? live?.yaml ?? '';
export const viewOf = ({ draft, live }: DraftState): ManifestView =>
    draft?.view ?? live?.view ?? {};

export const refusals = ({ refused }: DraftState) => Object.keys(refused).length;
const isWrong = ({ draft }: DraftState) => draft !== null && draft.view === null;

export const isEditing = (state: DraftState) =>
    state.draft !== null || state.pending > 0 || refusals(state) > 0 || state.typing !== null;

export function isPreviewed(state: DraftState): boolean {
    const { previewed, live } = state;
    return previewed !== null && !isWrong(state) && previewed.yaml === yamlOf(state)
        && previewed.instance === live?.instance && previewed.generation === live.generation;
}

export const removals = ({ previewed }: DraftState) =>
    previewed?.changes.filter(change => change.action === 'delete').length ?? 0;

const isReady = (state: DraftState) =>
    state.live !== null && state.live.can_apply && state.busy === null && !refusals(state);

export const canPreview = (state: DraftState) => isReady(state) && !isWrong(state);
/** Only what was seen in a preview, of the state there still is. */
export const canApply = (state: DraftState) => isReady(state) && isPreviewed(state)
    && state.previewed!.changes.length > 0 && (state.confirmed || !removals(state));
export const canDiscard = (state: DraftState) => state.busy === null
    && (state.draft !== null || refusals(state) > 0 || state.overriding.length > 0);

const without = (refused: DraftState['refused'], key: string | undefined) =>
    Object.fromEntries(Object.entries(refused).filter(([other]) => other !== key));

const answer = ({ pending, answered }: DraftState) =>
    ({ pending: pending - 1, answered: answered + 1 });

/** With nothing left to protect the page follows again, and there is nothing to tell. */
const following = (state: DraftState): DraftState =>
    (isEditing(state) ? state : { ...state, elsewhere: [] });

/** Another state than the one the page had, not caused by an apply of its own. */
function moved(state: DraftState, live: ManifestState): DraftState {
    const { live: old, draft } = state;
    const next = { ...state, live, previewed: null, applied: false };
    if (!old || !isEditing(state)) return next;
    if (draft?.view && !state.pending && !refusals(state)
        && !differences(draft.view, live.view).length) {
        return { ...next, draft: null, elsewhere: [] };  // What it asked for is running.
    }
    const found = compare(old.view, live.view);
    if (old.instance !== live.instance) found.unshift('The orchestrator was started again');
    if (!found.length) found.push('Settings made in code');
    return { ...next, elsewhere: [...state.elsewhere, ...found].slice(-LINES_KEPT) };
}

type Handlers = {
    [K in keyof Payloads]: (state: DraftState, action: Payloads[K]) => DraftState;
};

const editing = {
    typing: (state, { key, on }) => {
        if (on) return state.typing === key ? state : { ...state, typing: key };
        return state.typing === key ? following({ ...state, typing: null }) : state;
    },
    sent: (state, { key }) => ({
        ...state, pending: state.pending + 1, typing: state.typing === key ? null : state.typing,
    }),
    edited: (state, { yaml, view, key }) => {
        // Back where it started, whatever the way the YAML is written.
        const back = yaml === state.live!.yaml || !differences(state.live!.view, view).length;
        return {
            ...state, ...answer(state), refused: without(state.refused, key),
            draft: back ? null : { yaml, view, error: null, unchecked: false },
            elsewhere: back ? [] : state.elsewhere, applied: false, failure: null, stopped: null,
        };
    },
    unneeded: state => following({ ...state, ...answer(state) }),
    failed: (state, { detail, key, value = '' }) => {
        const next = { ...state, ...answer(state) };
        // Without a field there is nothing to correct, only something to repeat.
        if (key === undefined) return { ...next, failure: detail };
        return { ...next, refused: { ...state.refused, [key]: { value, detail } } };
    },
    forgotten: (state, { key }) => following({ ...state, refused: without(state.refused, key) }),
    overridden: (state, { key, on }) => {
        const others = state.overriding.filter(other => other !== key);
        if (on) return { ...state, overriding: [...others, key] };
        return following({ ...state, overriding: others, refused: without(state.refused, key) });
    },
    adding: (state, { key, values }) =>
        ({ ...state, adding: { ...state.adding, [key]: values } }),
    discarded: state => ({
        ...state, draft: null, previewed: null, elsewhere: [], overriding: [], refused: {},
        failure: null, stopped: null,
    }),
} satisfies Partial<Handlers>;

const text = {
    typed: (state, { yaml }) => ({
        ...state, applied: false, failure: null, stopped: null,
        ...(yaml === state.live?.yaml ? { draft: null, elsewhere: [] }
            : { draft: { yaml, view: null, error: null, unchecked: false } }),
    }),
    checking: state => (state.draft
        ? { ...state, draft: { ...state.draft, unchecked: false } } : state),
    checked: (state, { yaml, view, error, unchecked }) => {
        if (state.draft?.yaml !== yaml) return state;  // Typed further meanwhile.
        if (!error && yaml === state.live?.yaml) return following({ ...state, draft: null });
        return { ...state, draft: { yaml, view, error, unchecked } };
    },
} satisfies Partial<Handlers>;

const submitting = {
    received: (state, { live, asked }) => {
        const { busy, epoch } = state;
        if (asked < epoch || busy === 'preview' || busy === 'apply') return state;
        const old = state.live;
        const same = (...names: (keyof ManifestState)[]) => names.every(k => old?.[k] === live[k]);
        // Started again since, from its file: what was applied is a draft once more.
        if (busy && !same('instance')) return moved({ ...state, busy: null }, live);
        if (busy) return { ...state, live, draft: null, busy: null, elsewhere: [] };
        if (!same('instance', 'generation')) return moved(state, live);
        // Drawn again only for what may differ, when the server was started again.
        return same('can_apply', 'read_only') ? state : { ...state, live };
    },
    unread: state => (state.busy === 'reading' ? { ...state, busy: null } : state),
    submitted: (state, { what }) => ({ ...state, busy: what, applied: false, stopped: null }),
    previewed: (state, { yaml, instance, generation, changes }) => ({
        ...state, busy: null, previewed: { yaml, instance, generation, changes },
        elsewhere: [], confirmed: false, failure: null,
    }),
    confirmed: (state, { on }) => ({ ...state, confirmed: on }),
    // The draft stays until the new state is read: the old one is no longer true, and an
    // edit made on it would undo the apply.
    applied: (state, { at }) => ({
        ...state, busy: 'reading', epoch: at, applied: true, previous: state.live!.yaml,
        previewed: null, elsewhere: [], overriding: [], refused: {}, failure: null,
    }),
    stopped: (state, { what, detail, at }) => ({
        ...state, busy: null, stopped: detail,
        ...(what === 'apply' && { epoch: at, previewed: null }),
    }),
} satisfies Partial<Handlers>;

const HANDLERS: Handlers = { ...editing, ...text, ...submitting };

/** Drops what belongs to a field or to a preview that is no longer there. */
function tidy(state: DraftState): DraftState {
    const { live, refused, overriding, confirmed } = state;
    const next = confirmed && !isPreviewed(state) ? { ...state, confirmed: false } : state;
    if (!live || isWrong(state)) return next;
    const view = viewOf(state);
    const gone = [...Object.keys(refused), ...overriding].filter(key => !exists(live, view, key));
    if (!gone.length) return next;
    return {
        ...next, overriding: overriding.filter(key => !gone.includes(key)),
        refused: gone.reduce(without, refused),
    };
}

export function reduce(state: DraftState, action: DraftAction): DraftState {
    // TypeScript cannot see that the handler is the one of this very action.
    const handler = HANDLERS[action.type] as (state: DraftState, action: DraftAction) => DraftState;
    return tidy(handler(state, action));
}
