// The state of the page that edits the running configuration, and what can be asked of
// it. The draft is YAML text: nothing here turns a number into one of JavaScript.
import type { ManifestChange, ManifestState, ManifestView, NamedJob } from '../../api/types';
import { lookUp } from './edits';
import type { FormOf } from './fields';
import { NO_ROUTES, type RouteIds } from './routeIds';

export interface Draft {
    yaml: string;
    /** null until the text has been checked, and when it is wrong. */
    view: ManifestView | null;
    error: string | null;
    /** The text got no answer: it is to be checked again. */
    unchecked: boolean;
}

export interface Preview {
    yaml: string; instance: string; generation: number; changes: ManifestChange[];
    /** The version of each Job of the draft, null for one that was not there. */
    jobs: Record<string, string | null>;
}

export interface DraftState {
    /** The last configuration read. */
    live: ManifestState | null;
    draft: Draft | null;
    /** Which is which of the Routes in the form. */
    routes: RouteIds;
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
    /** The Jobs that only the program applied and the draft names, as they are. */
    opened: Record<string, NamedJob>;
    /** Those being read for the draft, and why one could not be. */
    opening: Record<string, { failed?: string }>;
    /** The workload_id of the Jobs that left the manifest: their last run may still be stopping. */
    removed: string[];
}

export const START: DraftState = {
    live: null, draft: null, routes: NO_ROUTES, previewed: null, previous: null, refused: {},
    elsewhere: [], busy: null, pending: 0, answered: 0, epoch: 0, typing: null, overriding: [],
    confirmed: false, applied: false, failure: null, stopped: null, adding: {},
    opened: {}, opening: {}, removed: [],
};

export const yamlOf = ({ draft, live }: DraftState) => draft?.yaml ?? live?.yaml ?? '';
export const viewOf = ({ draft, live }: DraftState): ManifestView =>
    draft?.view ?? live?.view ?? {};

/** Whether the draft names a Job that the running manifest does not have. */
export const isOnlyDrafted = (state: DraftState, name: string) =>
    lookUp(viewOf(state).jobs, name) !== undefined
    && lookUp(state.live?.view.jobs, name) === undefined;

/**
 * What the form starts from: what is running, and the Jobs of the program that the
 * draft takes over. Those are no part of the manifest yet, so whether there is a draft
 * at all is told from `live` alone.
 */
export function baseOf(state: DraftState): ManifestState {
    const live = state.live!;
    const jobs = Object.values(state.opened).filter(({ name }) => isOnlyDrafted(state, name));
    if (!jobs.length) return live;
    return {
        ...live,
        agents: Object.assign({}, live.agents, ...jobs.map(({ agents }) => agents)),
        view: {
            ...live.view,
            jobs: {
                ...live.view.jobs, ...Object.fromEntries(jobs.map(({ name, view }) => [name, view])),
            },
        },
        code_only: [...live.code_only, ...jobs.flatMap(({ code_only }) => code_only)],
    };
}

/** Only with a state: there is no form before. */
export const formOf = (state: DraftState): FormOf => ({
    live: baseOf(state), view: viewOf(state), known: state.routes.known, overriding: state.overriding,
});

export const refusals = ({ refused }: DraftState) => Object.keys(refused).length;
/** The text cannot be read, or nobody knows yet: the form is of something else. */
export const isWrong = ({ draft }: DraftState) => draft !== null && draft.view === null;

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
