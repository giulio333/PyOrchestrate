import { expect, test } from 'vitest';
import { change, viewOf } from './filters';

const view = (search: string) => viewOf(new URLSearchParams(search));
const changed = (search: string, values: Record<string, string | null>) =>
    change(new URLSearchParams(search), values).toString();

test('opens on what happened, and on every event when asked or for a type', () => {
    expect(view('')).toBe('happened');
    expect(view('agent=collector')).toBe('happened');
    expect(view('view=else')).toBe('happened');
    expect(view('view=all')).toBe('all');
    expect(view('type=agent_error')).toBe('all');
});

test('the other filters survive another view, but for the type, which has only one', () => {
    expect(changed('agent=coll', { view: 'all' })).toBe('agent=coll&view=all');
    expect(changed('agent=coll&view=all&type=INIT', { view: null }))
        .toBe('agent=coll');
});

test('a type taken off leaves the view it had chosen', () => {
    expect(changed('type=INIT', { type: null })).toBe('view=all');
    expect(changed('type=INIT&agent=a', { type: null, agent: null })).toBe('view=all');
    expect(changed('agent=a', { agent: null })).toBe('');
    // What means every event already is left as it is.
    expect(changed('type=INIT', { view: 'all' })).toBe('type=INIT');
});
