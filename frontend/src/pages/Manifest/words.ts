// What the page says: of the draft, beside a field, and in the file to keep.
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import { type Note, settled } from '../headline';
import { differences } from './differences';
import { type DraftState, isPreviewed } from './draft';
import { lookUp, type Path } from './edits';
import { settingsOf } from './fields';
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
function trouble({ draft, failure, refused, routes }: DraftState): Note | null {
    if (draft?.error) return { note: draft.error, tone: 'bad' };
    if (draft && !draft.view) return { note: 'Checking your draft' };
    const [first] = Object.entries(refused);
    if (first) return { note: `${fieldName(first[0], routes)}: ${first[1].detail}`, tone: 'bad' };
    return failure ? { note: failure, tone: 'bad' } : null;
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

/** `was` is undefined for what is new. */
export function wasHint(was: string | undefined, is: string): string {
    if (was === undefined || was === is) return '';
    return `Was ${was || 'empty'}`;
}

/** Where a setting of a Deployment comes from, or what it was. */
export function settingHint(
    live: ManifestState, view: ManifestView, name: string, field: string, overriding: string[],
): string {
    const rowIn = (each: ManifestView, taken: string[] = []) =>
        settingsOf(live, each, name, taken).find(item => item.field === field);
    const row = rowIn(view, overriding);
    const old = rowIn(live.view);
    if (row?.is === 'value' && row.inCode) return described(rowIn(view), true);
    // Told apart with quotes: the text 5 and the number 5 are not the same.
    if (lookUp(live.view.deployments, name) && described(old) !== described(row)) {
        return `Was ${described(old, true) || 'empty'}`;
    }
    if (row?.is === 'reference') return 'From a ConfigMap';
    if (row?.is === 'code') return 'Set in code';
    return row?.value ? '' : 'Class default';
}

export function readyHint(workload: Workload | undefined): string {
    if (!workload) return 'Not running yet';
    const { ready, desired_replicas } = workload;
    return settled(workload) ? `${ready} ready` : `${ready} of ${desired_replicas} ready`;
}

export function jobState({ result, stopping, active, starting }: Workload): string {
    if (result) return result;
    if (stopping) return 'stopping';
    return active || starting ? 'running' : 'waiting';
}

/** The YAML to start from next time, and what it does not hold. */
export function fileOf(yaml: string, live: ManifestState, workloads: Workload[]): string {
    const missing = [
        ...live.code_only.map(item => item.path),
        ...workloads.filter(item => item.workload_type === 'job').map(item => ['jobs', item.name]),
    ];
    if (!missing.length) return yaml;
    // Quoted, because a name may contain a line break.
    const lines = missing.map(path => `#   ${JSON.stringify(path.join('.'))}\n`);
    return `# Not in this file, set in code:\n${lines.join('')}${yaml}`;
}
