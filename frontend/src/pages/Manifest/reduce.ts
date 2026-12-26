// What changes the state of the page, one action at a time.
import type { ManifestState, ManifestView, NamedJob, Workload } from '../../api/types';
import { compare, differences } from './differences';
import {
    type Draft, type DraftState, formOf, isEditing, isOnlyDrafted, isPreviewed, isWrong,
    type Preview, refusals,
    viewOf,
} from './draft';
import { type Edit, lookUp } from './edits';
import { exists } from './fields';
import { type Known, matched, replayed } from './routeIds';

const LINES_KEPT = 20;

interface Payloads {
    /** `workloads`: those read with it. */
    received: { live: ManifestState; asked: number; workloads?: Workload[] };
    /** The new state cannot be read back: the server refuses to give it. */
    unread: object;
    typing: { key: string; on: boolean };
    sent: { key?: string };
    edited: {
        yaml: string; view: ManifestView; key?: string;
        /** The edits, and the Routes of the view they were made on. */
        made?: { edits: Edit[]; on: Known[] };
    };
    /** An edit that had nothing to change. */
    unneeded: { key?: string };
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
    /** The definition of a Job is asked for. */
    opening: { name: string };
    opened: { job: NamedJob; instance: string };
    /** Nothing more is awaited of it: the draft names it, or `detail` says why not. */
    unopened: { name: string; detail?: string };
}
export type DraftAction = { [K in keyof Payloads]: { type: K } & Payloads[K] }[keyof Payloads];

const without = <T>(record: Record<string, T>, key: string | undefined): Record<string, T> =>
    Object.fromEntries(Object.entries(record).filter(([other]) => other !== key));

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

/** The Jobs that the manifest had and `live` has not, with those that were gone before. */
function removedBy(state: DraftState, live: ManifestState, workloads: Workload[]): string[] {
    const left = workloads.filter(({ workload_type, name }) => workload_type === 'job'
        && lookUp(state.live?.view.jobs, name) && !lookUp(live.view.jobs, name));
    if (!left.length) return state.removed;
    const listed = state.removed.filter(id => workloads.some(item => item.workload_id === id));
    return [...new Set([...listed, ...left.map(item => item.workload_id)])];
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
    edited: (state, { yaml, view, key, made }) => {
        // Back where it started, whatever the way the YAML is written.
        const back = yaml === state.live!.yaml || !differences(state.live!.view, view).length;
        const { routes } = state;
        return {
            ...state, ...answer(state), refused: without(state.refused, key),
            draft: back ? null : { yaml, view, error: null, unchecked: false },
            routes: made ? replayed(made.on, made.edits, view, routes.next) : routes,
            elsewhere: back ? [] : state.elsewhere, applied: false, failure: null, stopped: null,
        };
    },
    unneeded: (state, { key }) =>
        following({ ...state, ...answer(state), refused: without(state.refused, key) }),
    failed: (state, { detail, key, value = '' }) => {
        const next = { ...state, ...answer(state) };
        // Without a field there is nothing to correct, only something to repeat.
        if (key === undefined) return { ...next, failure: detail };
        return { ...next, refused: { ...state.refused, [key]: { value, detail } } };
    },
    forgotten: (state, { key }) => following({
        ...state, refused: without(state.refused, key),
        typing: state.typing === key ? null : state.typing,
    }),
    overridden: (state, { key, on }) => {
        const others = state.overriding.filter(other => other !== key);
        if (on) return { ...state, overriding: [...others, key] };
        return following({ ...state, overriding: others, refused: without(state.refused, key) });
    },
    adding: (state, { key, values }) =>
        ({ ...state, adding: { ...state.adding, [key]: values } }),
    discarded: state => ({
        ...state, draft: null, previewed: null, elsewhere: [], overriding: [], refused: {},
        failure: null, stopped: null, opened: {}, opening: {},
    }),
} satisfies Partial<Handlers>;

const jobs = {
    opening: (state, { name }) =>
        ({ ...state, opening: { ...state.opening, [name]: {} } }),
    opened: (state, { job, instance }) => (instance === state.live?.instance
        ? { ...state, opened: { ...state.opened, [job.name]: job } } : state),
    unopened: (state, { name, detail }) => {
        const others = without(state.opening, name);
        // Not by assignment, for a Job called `__proto__`.
        return { ...state, opening:
            detail === undefined ? others : { ...others, [name]: { failed: detail } } };
    },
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
    received: (state, { live, asked, workloads = [] }) => {
        const { busy, epoch } = state;
        if (asked < epoch || busy === 'preview' || busy === 'apply') return state;
        if (state.live && state.live.instance !== live.instance) {
            state = { ...state, opened: {}, opening: {}, removed: [] };  // Of the one before.
        } else {
            const removed = removedBy(state, live, workloads);
            if (removed !== state.removed) state = { ...state, removed };
        }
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
    previewed: (state, { yaml, instance, generation, changes, jobs }) => ({
        ...state, busy: null, previewed: { yaml, instance, generation, changes, jobs },
        elsewhere: [], confirmed: false, failure: null,
        // One that the program has removed is new again.
        opened: Object.fromEntries(
            Object.entries(state.opened).filter(([name]) => lookUp(jobs, name) !== null)),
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

const HANDLERS: Handlers = { ...editing, ...jobs, ...text, ...submitting };

/** Those that the draft names, or that Edit is about to put in it. */
function stillOpened(state: DraftState): DraftState {
    const { opened, opening } = state;
    const names = Object.keys(opened);
    const kept = names.filter(name => isOnlyDrafted(state, name)
        || (lookUp(opening, name) && lookUp(opening, name)!.failed === undefined));
    if (kept.length === names.length) return state;
    return { ...state, opened: Object.fromEntries(kept.map(name => [name, opened[name]!])) };
}

/** Follows the Routes; drops what belongs to a field or to a preview no longer there. */
function tidy(state: DraftState): DraftState {
    const { live, refused, overriding, confirmed } = state;
    let next = confirmed && !isPreviewed(state) ? { ...state, confirmed: false } : state;
    if (!live || isWrong(state)) return next;
    const routes = matched(state.routes, viewOf(state));
    if (routes !== state.routes) next = { ...next, routes };
    next = stillOpened(next);
    const form = formOf(next);
    const gone = [...Object.keys(refused), ...overriding].filter(key => !exists(form, key));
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
