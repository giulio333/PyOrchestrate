// What the page says: of the draft, beside a field, and in the file to keep.
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import { type Note, settled } from '../headline';
import { neverRan } from '../jobs';
import { ENDS } from '../lines';
import { differences } from './differences';
import { baseOf, type DraftState, isPreviewed, viewOf, yamlOf } from './draft';
import { lookUp, type Path, routesOf, type Workloads } from './edits';
import { type SettingRow, settingsOf } from './fields';
import type { RouteIds } from './routeIds';
import { described } from './rows';

/** `collector interval`: what a person calls the field that goes by `key`. */
export function fieldName(key: string, { known }: RouteIds): string {
    const path = JSON.parse(key) as Path;
    if (path[0] === 'orchestrator') return 'Worker slots';
    const route = path[0] === 'gateway' && known.find(({ id }) => id === path[2]);
    return `${route ? route.path : path[1]} ${path.at(-1)}`;
}

/** What keeps the draft from being previewed, if anything does. */
function trouble({ draft, refused, routes }: DraftState): Note | null {
    if (draft?.error) return { note: draft.error, tone: 'bad' };
    if (draft && !draft.view) return { note: 'Checking your draft' };
    const [first] = Object.entries(refused);
    return first
        ? { note: `${fieldName(first[0], routes)}: ${first[1].detail}`, tone: 'bad' } : null;
}

/** Only the server knows how many changes a draft makes, and says it in a preview. */
function ofDraft(state: DraftState): Note {
    const { live, draft, previewed } = state;
    const count = isPreviewed(state) ? previewed!.changes.length : null;
    if (count === 0 || !differences(live!.view, draft!.view!).length) {
        return { note: 'Your draft says what is already running' };
    }
    const has = count === null ? 'You have a draft'
        : `Your draft has ${count} ${count === 1 ? 'change' : 'changes'}`;
    return { note: `${has}. Nothing changes until you apply it.` };
}

/** The one line under the title. `current`: the last reading brought the state. */
export function noteOf(state: DraftState, current: boolean): Note {
    const { live, draft, busy, applied } = state;
    if (live && !live.can_apply) return { note: `Read only. ${live.read_only}` };
    const wrong = trouble(state);
    if (wrong) return wrong;
    if (draft && busy !== 'reading') return ofDraft(state);
    if (!current) return { note: 'This is the last known state' };
    if (applied) return { note: 'Applied', tone: 'good' };
    return { note: 'The page follows the orchestrator' };
}

/** The workloads that another one depends on, as the form and a preview say them. */
export const listed = (names: string[]) => names.join(', ') || 'Nothing';

/** `was` is undefined for what is new. */
export function wasHint(was: string | undefined, is: string): string {
    if (was === undefined || was === is) return '';
    return `Was ${was || 'empty'}`;
}

/** `given`: without what is taken over from the code. `old`: null for what is new. */
function hintOf(
    row: SettingRow, given: SettingRow | undefined, old: SettingRow | undefined | null,
    section: Workloads,
): string {
    // The replicas of a Deployment go on with the value they have; a Job would fail.
    if (section === 'jobs' && row.is === 'reference' && !row.value) return 'No longer there';
    if (row.is === 'value' && row.inCode) return described(given, true);
    // Told apart with quotes: the text 5 and the number 5 are not the same.
    if (old !== null && described(old) !== described(row)) {
        return `Was ${described(old, true) || 'empty'}`;
    }
    if (row.is === 'reference') return 'From a ConfigMap';
    if (row.is === 'code') return 'Set in code';
    return row.value ? '' : 'Class default';
}

/** The settings of a Deployment or a Job, and where each comes from or what it was. */
export function hintedSettings(
    live: ManifestState, view: ManifestView, name: string, overriding: string[],
    section: Workloads = 'deployments',
): { row: SettingRow; hint: string }[] {
    const rows = settingsOf(live, view, name, overriding, section);
    const find = (from: SettingRow[], field: string) => from.find(item => item.field === field);
    const given = overriding.length ? settingsOf(live, view, name, [], section) : rows;
    const old = lookUp<unknown>(live.view[section], name) !== undefined
        && settingsOf(live, live.view, name, [], section);
    return rows.map(row => ({
        row,
        hint: hintOf(row, find(given, row.field), old ? find(old, row.field) : null, section),
    }));
}

export function readyHint(workload: Workload | undefined): string {
    if (!workload) return 'Not running yet';
    const { ready, desired_replicas } = workload;
    return settled(workload) ? `${ready} ready` : `${ready} of ${desired_replicas} ready`;
}

export function jobState(job: Workload): string {
    const { result, stopping, active, starting } = job;
    if (neverRan(job)) return 'Never run';
    if (result) return ENDS[result].state;
    if (stopping) return 'Stopping';
    return active || starting ? 'Running' : 'Waiting';
}

/**
 * The Jobs that only the program manages. One of the manifest that the draft removes is
 * not among them: applying the draft, it goes, once its run has stopped.
 */
export const codeJobs = (state: DraftState, workloads: Workload[], view = viewOf(state)) =>
    workloads.filter(({ workload_type, name, workload_id }) => workload_type === 'job'
        && !state.removed.includes(workload_id)
        && [view, state.live?.view].every(each => lookUp(each?.jobs, name) === undefined));

/** What nothing else can be called. One that the draft has removed can be written again. */
export const namesInUse = (state: DraftState, view: ManifestView, workloads: Workload[]) => [
    ...Object.keys(view.deployments ?? {}), ...Object.keys(view.jobs ?? {}),
    ...codeJobs(state, workloads, view).map(({ name }) => name),
];

/** Whether `view` has a value of its own for what the code sets at `path`. */
function holds(view: ManifestView, path: string[]): boolean {
    const [section, name = '', part, field] = path;
    if (section === 'orchestrator') return lookUp(view.orchestrator, name) !== undefined;
    if (section === 'services') return lookUp(view.services, name) !== undefined;
    if (section === 'gateway') return routesOf(view).some(route => String(route?.path) === part);
    // Of a whole configuration set in code, some values are not all of it.
    if (field === undefined) return false;
    const { config, configRefs } = lookUp(section === 'jobs' ? view.jobs : view.deployments, name)
        ?? {};
    return (lookUp(config, field) ?? lookUp(configRefs, field)) !== undefined;
}

/** The YAML to start from next time, and what it does not hold. */
export function fileOf(state: DraftState, workloads: Workload[]): string {
    const [yaml, view] = [yamlOf(state), viewOf(state)];
    const missing = [
        ...baseOf(state).code_only.map(item => item.path)
            // Of a Job that is not in the file there is nothing to miss.
            .filter(([section, name = '']) =>
                section !== 'jobs' || lookUp(view.jobs, name) !== undefined)
            .filter(path => !holds(view, path)),
        ...codeJobs(state, workloads).map(({ name }) => ['jobs', name]),
    ];
    if (!missing.length) return yaml;
    // Quoted, because a name may contain a line break.
    const lines = missing.map(path => `#   ${JSON.stringify(path.join('.'))}\n`);
    return `# Not in this file, set in code:\n${lines.join('')}${yaml}`;
}
