// What the index of the page lists: the sections of the form, the resources in them,
// and what the draft does to each.
import type { ManifestView } from '../../api/types';
import { differences } from './differences';
import { baseOf, type DraftState, viewOf } from './draft';
import { lookUp, type Path, routesOf } from './edits';
import { keyOf } from './fields';
import { matched } from './routeIds';

/** The worst of what there is to say: a refusal, then what is new, then an edit. */
export type Sign = 'Refused' | 'Added' | 'Edited';

export interface Entry {
    /** The place in the form. */
    key: string;
    name: string;
    sign?: Sign;
}

/** A section of the form. */
export interface Part {
    key: string;
    title: string;
    entries: Entry[];
    /** How many things it holds, those without an entry too; 0 is not worth saying. */
    count: number;
    refused: boolean;
    /** How many differ from what is running, the new ones too. */
    edited: number;
}

/** What a section or a resource goes by. A Route has its number: its path can be edited. */
export const placeOf = (...path: Path) => keyOf(path);

/** The resource that something at `path` belongs to, or the section when it has none. */
export function ownerOf(path: Path): string {
    const [section] = path;
    if (section === 'orchestrator') return placeOf(section);
    return placeOf(...path.slice(0, section === 'gateway' ? 3 : 2));
}

/** The sections whose resources go by their name. */
export type Named = 'deployments' | 'configMaps' | 'services' | 'jobs';

interface Listed { key: string; name: string; isNew: boolean; differs: boolean }

/** The resources of `view` in the order of the form, section by section. */
function resourcesOf(state: DraftState, view: ManifestView) {
    const live = state.live?.view ?? {};
    // A Job that the draft takes over is there already, though not in the manifest.
    const base = state.live ? baseOf(state).view : {};
    // The view of a draft that cannot be read is the one that is running.
    const changed = new Set(differences(live, view).map(({ path }) => ownerOf(path)));
    const named = (section: Named): Listed[] =>
        Object.keys(view[section] ?? {}).map(name => ({
            key: placeOf(section, name), name,
            isNew: lookUp<unknown>(base[section], name) === undefined,
            differs: changed.has(placeOf(section, name)),
        }));
    const old = routesOf(live).map(route => String(route?.path));
    const routes = matched(state.routes, view).known.map(({ id, path }): Listed => ({
        key: placeOf('gateway', 'routes', id), name: path, isNew: !old.includes(path),
        // What differs is told by address.
        differs: changed.has(placeOf('gateway', 'routes', path)),
    }));
    return { named, routes, slots: changed.has(placeOf('orchestrator')) };
}

/** `jobsInCode`: how many Jobs only the program manages. They may be hundreds: no names. */
export function partsOf(state: DraftState, jobsInCode: number): Part[] {
    const view = viewOf(state);
    const { named, routes, slots } = resourcesOf(state, view);
    const refused = new Set(Object.keys(state.refused).map(key => ownerOf(JSON.parse(key) as Path)));
    const signOf = ({ key, isNew, differs }: Listed): Sign | undefined => {
        if (refused.has(key)) return 'Refused';
        if (isNew) return 'Added';
        return differs ? 'Edited' : undefined;
    };
    const listed = (section: string, title: string, resources: Listed[]): Part => ({
        key: placeOf(section), title, count: resources.length,
        entries: resources.map(item => ({ key: item.key, name: item.name, sign: signOf(item) })),
        refused: resources.some(({ key }) => refused.has(key)),
        edited: resources.filter(({ isNew, differs }) => isNew || differs).length,
    });
    const orchestrator = placeOf('orchestrator');
    const jobs = listed('jobs', 'Jobs', named('jobs'));
    return [
        listed('deployments', 'Deployments', named('deployments')),
        listed('configMaps', 'ConfigMaps', named('configMaps')),
        listed('services', 'Services', named('services')),
        listed('gateway', 'Routes', routes),
        {
            key: orchestrator, title: 'Orchestrator', count: 0, entries: [],
            refused: refused.has(orchestrator), edited: Number(slots),
        },
        { ...jobs, count: jobs.count + jobsInCode },
    ];
}
