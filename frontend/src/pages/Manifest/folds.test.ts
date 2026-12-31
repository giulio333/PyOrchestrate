import { expect, test } from 'vitest';
import type { Sign } from './entries';
import { placeOf } from './entries';
import { opening, type Seen } from './folds';

const APP = placeOf('deployments', 'app');
const DB = placeOf('deployments', 'db');
const interval = placeOf('deployments', 'app', 'config', 'interval');
const refusal = (value: string) => ({ value, detail: 'Must be a number' });

const seen = (changes: Partial<Seen> = {}): Seen => ({
    refused: {}, answered: 1, signs: new Map<string, Sign | undefined>([[APP, undefined]]), ...changes,
});

test('a value just refused opens its resource, once', () => {
    const refused = seen({ refused: { [interval]: refusal('x') } });
    expect(opening(seen(), refused)).toEqual([APP]);
    // Closed by the person, it stays so: also when leaving the field sends it again.
    expect(opening(refused, seen({ refused: { [interval]: refusal('x') } }))).toEqual([]);
    expect(opening(refused, seen({ refused: { [interval]: refusal('y') } }))).toEqual([APP]);
    expect(opening(refused, seen())).toEqual([]);
});

test('a capability that is refused opens its Route', () => {
    const key = placeOf('gateway', 'routes', 2, 'capabilities', 'read');
    expect(opening(seen(), seen({ refused: { [key]: refusal('true') } })))
        .toEqual([placeOf('gateway', 'routes', 2)]);
});

test('what an edit of the form adds is open', () => {
    const added = new Map<string, Sign | undefined>([[APP, undefined], [DB, 'Added']]);
    expect(opening(seen(), seen({ answered: 2, signs: added }))).toEqual([DB]);
    // Written in the YAML, or running since an apply made elsewhere.
    expect(opening(seen(), seen({ signs: added }))).toEqual([]);
    const elsewhere = new Map<string, Sign | undefined>([[APP, 'Edited'], [DB, undefined]]);
    expect(opening(seen(), seen({ answered: 2, signs: elsewhere }))).toEqual([]);
});
