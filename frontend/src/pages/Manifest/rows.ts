// What a preview says, one row for each change of the server. The server names no
// value: from what and to what is read in the two configurations.
import type { ManifestChange, ManifestState, ManifestView } from '../../api/types';
import type { ChangedField } from '../../ui/ChangeRow';
import { type Difference, differences, quoted } from './differences';
import { baseOf, type DraftState, isPreviewed, viewOf } from './draft';
import { lookUp, type Workloads } from './edits';
import { type Named, placeOf } from './entries';
import { type SettingRow, settingsOf } from './fields';

const SECTIONS: Record<string, string[]> = {
    deployment: ['deployments'], configMap: ['configMaps'], service: ['services'],
    route: ['gateway', 'routes'], job: ['jobs'],
};
// For a Deployment or a Job the name is enough: the pages know it by that.
const KINDS: Record<string, string> = {
    configMap: 'ConfigMap ', service: 'Service ', route: 'Route ',
};

export interface Row {
    name: string;
    /** The place in the form, when it has one. */
    at?: string;
    removed: boolean;
    word?: 'Added' | 'Removed';
    fields: ChangedField[];
    effect: string;
}

const within = (path: string[], place: string[]) => place.every((part, i) => path[i] === part);

/** What a setting is, in one text; `plain` as the form writes it, without quotes. */
export function described(row: SettingRow | undefined, plain = false): string {
    if (row?.is === 'reference') return row.source;
    if (row?.is === 'code') return row.text === null ? 'the one set in code' : `${row.text} in code`;
    if (!row?.value) return plain ? 'the class default' : 'class default';
    if ('text' in row.value) return row.value.text;
    return plain ? row.value.string : quoted(row.value.string);
}

// Each with what it is when it is left out.
const PLAIN: Record<Workloads, Record<string, unknown>> = {
    deployments: { agent: undefined, replicas: undefined, dependsOn: [], description: 'none' },
    jobs: {
        agent: undefined, maxAttempts: 1, start: 'auto', dependsOn: [], description: 'none',
    },
};

const said = (value: unknown) =>
    (Array.isArray(value) ? value.join(', ') || 'nothing' : String(value));

function workloadFields(
    live: ManifestState, view: ManifestView, section: Workloads, name: string,
): ChangedField[] {
    const [old, now] = [live.view, view].map(each => ({
        item: lookUp<Record<string, unknown>>(
            each[section] as Record<string, Record<string, unknown>> | undefined, name),
        settings: settingsOf(live, each, name, [], section),
    })) as [Side, Side];
    const plain = Object.entries(PLAIN[section]).map(([field, unsaid]) => ({
        field, before: said(old.item?.[field] ?? unsaid), after: said(now.item?.[field] ?? unsaid),
    }));
    const names = new Set([...now.settings, ...old.settings].map(row => row.field));
    const settings = [...names].map(field => ({
        field,
        before: described(old.settings.find(row => row.field === field)),
        after: described(now.settings.find(row => row.field === field)),
    }));
    return [...plain, ...settings].filter(({ before, after }) => before !== after);
}
interface Side { item: Record<string, unknown> | undefined; settings: SettingRow[] }

/** Of a Job that the page has not read, or not as it is now, the server says it. */
const told = ({ detail }: ManifestChange): ChangedField[] => detail.split(', ').flatMap(part => {
    const [, field, before, after] = /^(\S+) (.*) -> (.*)$/.exec(part) ?? [];
    return field ? [{ field, before: before!, after: after! }] : [];
});

function fieldsOf(
    live: ManifestState, view: ManifestView, place: string[], found: Difference[],
    change: ManifestChange, isKnown: boolean,
) {
    const [section] = place;
    if (section === 'jobs' && !isKnown) return told(change);
    if (section === 'deployments' || section === 'jobs') {
        return workloadFields(live, view, section, place[1]!);
    }
    return found.filter(({ path }) => within(path, place)).map(({ path, before, after }) => ({
        // The worker slots are a value and no field of anything.
        field: path.slice(place.length).join('.') || undefined,
        before: before ?? 'not set', after: after ?? 'not set',
    }));
}

/** The words of the server, without the values that the fields have told already. */
function effectOf(change: ManifestChange, fields: ChangedField[], live: ManifestState): string {
    const has = (name: string) => fields.some(({ field }) => field === name);
    const isTold = (part: string) => {
        if (part.startsWith('depends on ')) return has('dependsOn');
        if (part.startsWith('description ')) return has('description');
        return part.includes(' -> ')
            && fields.some(({ field }) => part.startsWith(field ? `${field} ` : ''));
    };
    const left = change.detail.split(', ').filter(part => !isTold(part));
    const detail = left.join(', ');
    if (change.action !== 'rollout') return detail;
    const count = Number(lookUp(live.view.deployments, change.name)?.replicas);
    const replicas = count === 1 ? '1 replica' : `${count || 'the'} replicas`;
    return [`Replaces ${replicas}`, detail].filter(Boolean).join(', ');
}

/** Of what is removed or made in code there is nothing in the form. */
function placeIn(state: DraftState, { kind, name }: ManifestChange): string | undefined {
    if (kind === 'orchestrator') return placeOf(kind);
    if (kind === 'route') {
        const route = state.routes.known.find(({ path }) => path === name);
        return route && placeOf('gateway', 'routes', route.id);
    }
    const section = SECTIONS[kind]?.[0] as Named | undefined;
    const isThere = section && lookUp<unknown>(viewOf(state)[section], name) !== undefined;
    return isThere ? placeOf(section, name) : undefined;
}

/** One row for each change, also when nothing differs that the page can name. */
export function changeRows(state: DraftState): Row[] {
    const { previewed } = state;
    if (!previewed || !isPreviewed(state)) return [];
    const live = baseOf(state);
    const isKnown = (name: string) => lookUp(live.view.jobs, name) !== undefined
        && [undefined, lookUp(previewed.jobs, name)].includes(lookUp(state.opened, name)?.version);
    const view = viewOf(state);
    const found = differences(live.view, view);
    return previewed.changes.map((change): Row => {
        const { kind, name, action } = change;
        const place = [...SECTIONS[kind] ?? [kind], name];
        const removed = action === 'delete';
        const word = removed ? 'Removed' : 'Added';
        const whole = removed || action === 'create';
        const fields = whole ? [] : fieldsOf(live, view, place, found, change, isKnown(name));
        const effect = effectOf(change, fields, live);
        return {
            name: kind === 'orchestrator' ? 'Worker slots' : `${KINDS[kind] ?? ''}${name}`,
            at: placeIn(state, change), removed, ...(whole && { word }), fields,
            effect: effect || whole || fields.length ? effect : 'Changed',
        };
    });
}
