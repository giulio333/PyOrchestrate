import { describe, expect, test } from 'vitest';
import type { ManifestView } from '../../api/types';
import { type DraftState, START } from './draft';
import { type Part, partsOf, placeOf } from './entries';
import { manifest, named, VIEW, viewWith } from './fake';
import { matched, NO_ROUTES } from './routeIds';

const routes = matched(NO_ROUTES, VIEW);
const LIVE: DraftState = { ...START, live: manifest(), routes };

/** With a draft that reads `view`; null when it cannot be read. */
const drafted = (view: ManifestView | null, changes: Partial<DraftState> = {}): DraftState => ({
    ...LIVE, draft: { yaml: 'draft', view, error: view ? null : 'wrong', unchecked: false },
    ...changes,
});

const part = (state: DraftState, title: string) =>
    partsOf(state, 0).find(item => item.title === title)!;
const names = ({ entries }: Part) => entries.map(({ name }) => name);
/** Every sign there is, by name. */
const signs = (state: DraftState) => Object.fromEntries(partsOf(state, 0)
    .flatMap(({ entries }) => entries).filter(({ sign }) => sign)
    .map(({ name, sign }) => [name, sign]));
const refusal = { value: 'x', detail: 'Must be a number' };

describe('partsOf', () => {
    test('lists what the form has, in its order', () => {
        const parts = partsOf(LIVE, 2);
        expect(parts.map(({ title, count }) => [title, count])).toEqual([
            ['Deployments', 2], ['ConfigMaps', 1], ['Services', 2], ['Routes', 2],
            ['Orchestrator', 0], ['Jobs', 2],
        ]);
        expect(names(part(LIVE, 'Deployments'))).toEqual(['collector', 'publisher']);
        expect(names(part(LIVE, 'Routes'))).toEqual(['/capacity', '/news']);
        expect(names(part(LIVE, 'Orchestrator'))).toEqual([]);
    });

    test('has the Jobs also without any, as the form, which can add one', () => {
        expect(partsOf(LIVE, 0).at(-1)).toMatchObject({ title: 'Jobs', count: 0, entries: [] });
    });

    test('names the Jobs that a manifest manages, and only counts the others', () => {
        const live = manifest({ view: viewWith(view => {
            view.jobs = { export: { agent: 'Publisher' }, clean: { agent: 'Publisher' } };
        }) });
        const state = drafted(viewWith(view => {
            view.jobs = {
                export: { agent: 'Publisher', maxAttempts: 2 }, clean: { agent: 'Publisher' },
                nightly: named('nightly').view, more: { agent: 'Publisher' },
            };
        }), { live, opened: { nightly: named('nightly') } });
        // Taken over as it is: it is there already, and who manages it changes.
        expect(signs(state)).toEqual({ export: 'Edited', nightly: 'Edited', more: 'Added' });
        const jobs = partsOf(state, 2).at(-1)!;
        expect(names(jobs)).toEqual(['export', 'clean', 'nightly', 'more']);
        expect(jobs).toMatchObject({ count: 6, edited: 3 });
        expect(jobs.entries[0]!.key).toBe(placeOf('jobs', 'export'));
        const refused = drafted(state.draft!.view, { live, opened: {}, refused: {
            [placeOf('jobs', 'export', 'maxAttempts')]: refusal } });
        expect(signs(refused).export).toBe('Refused');
    });

    test('goes by the places of the form', () => {
        expect(partsOf(LIVE, 1).map(({ key }) => key)).toEqual(['deployments', 'configMaps',
            'services', 'gateway', 'orchestrator', 'jobs'].map(section => placeOf(section)));
        expect(part(LIVE, 'Services').entries[0]!.key).toBe(placeOf('services', 'app'));
        expect(part(LIVE, 'Routes').entries[1]!.key)
            .toBe(placeOf('gateway', 'routes', routes.known[1]!.id));
    });

    test('signs what differs from what is running', () => {
        const state = drafted(viewWith(view => { view.deployments.publisher!.replicas = 3; }));
        expect(signs(state)).toEqual({ publisher: 'Edited' });
        expect(partsOf(state, 0).map(({ edited }) => edited)).toEqual([1, 0, 0, 0, 0, 0]);
    });

    test('signs a value taken from elsewhere, and one of a ConfigMap', () => {
        expect(signs(drafted(viewWith(view => {
            view.deployments.collector!.configRefs = {};
            view.configMaps.site!.limit = { text: '11.0' };
        })))).toEqual({ collector: 'Edited', site: 'Edited' });
    });

    test('counts the worker slots as the Orchestrator', () => {
        const state = drafted(viewWith(view => { view.orchestrator.maxWorkers = 9; }));
        expect(part(state, 'Orchestrator')).toMatchObject({ edited: 1, refused: false });
        expect(signs(state)).toEqual({});
    });

    test('signs what is new, and counts it with what is edited', () => {
        const state = drafted(viewWith(view => {
            view.deployments.more = { agent: 'Publisher', replicas: 1 };
            view.deployments.publisher!.replicas = 3;
        }));
        expect(signs(state)).toEqual({ publisher: 'Edited', more: 'Added' });
        expect(part(state, 'Deployments')).toMatchObject({ edited: 2, count: 3 });
    });

    test('signs a Route under another path as a new one, as the preview does', () => {
        const view = viewWith(({ gateway }) => { gateway.routes![1]!.path = '/today'; });
        const known = [routes.known[0]!, { ...routes.known[1]!, path: '/today' }];
        const state = drafted(view, { routes: { ...routes, known } });
        expect(signs(state)).toEqual({ '/today': 'Added' });
        expect(part(state, 'Routes').entries[1]!.key)
            .toBe(placeOf('gateway', 'routes', routes.known[1]!.id));
    });

    test('signs what differs inside a Route', () => {
        expect(signs(drafted(viewWith(({ gateway }) => {
            gateway.routes![0]!.capabilities = [];
        })))).toEqual({ '/capacity': 'Edited' });
    });

    test('tells a refusal before the rest', () => {
        const state = drafted(viewWith(view => { view.deployments.publisher!.replicas = 3; }), {
            refused: {
                [placeOf('deployments', 'publisher', 'replicas')]: refusal,
                [placeOf('gateway', 'routes', routes.known[1]!.id, 'path')]: refusal,
                [placeOf('orchestrator', 'maxWorkers')]: refusal,
            },
        });
        expect(signs(state)).toEqual({ publisher: 'Refused', '/news': 'Refused' });
        expect(partsOf(state, 0).filter(({ refused }) => refused).map(({ title }) => title))
            .toEqual(['Deployments', 'Routes', 'Orchestrator']);
    });

    test('signs nothing in a draft that says what is running, or cannot be read', () => {
        expect(signs(drafted(viewWith(() => {})))).toEqual({});
        expect(signs(drafted(null))).toEqual({});
        expect(names(part(drafted(null), 'Deployments'))).toEqual(['collector', 'publisher']);
    });

    test('takes any name', () => {
        const state = drafted(viewWith(view => {
            view.deployments.constructor = { agent: 'Publisher', replicas: 1 } as never;
            view.gateway.routes!.push({ path: '/a"]b', service: 'app', capabilities: [] });
        }));
        expect(signs(state)).toEqual({ constructor: 'Added', '/a"]b': 'Added' });
    });
});
