import { expect, test } from 'vitest';
import { ANSWER, described, failed, sampler } from './fake';
import {
    agentHref, classesNote, classNote, connections, currentClass, firstParagraph, kindOf, lastPart,
    listed, namedAmong, openAt, orderClasses, outcome, place,
} from './words';

const check = (level: 'mistake' | 'warning' | 'tip') => ({
    level, code: 'x', title: `A ${level}`, text: 'Do this.', file: 'app.py', line: 3,
});
const made = (name: string, ...levels: ('mistake' | 'warning' | 'tip')[]) =>
    described({ id: `app.${name}`, name, checks: levels.map(check) });

test('the address of a class holds any identifier', () => {
    expect(agentHref('app.made.<locals>.Made#2')).toBe('/agents/app.made.%3Clocals%3E.Made%232');
});

test('what is wrong comes first, then what may be, then the rest, by name', () => {
    const classes = [
        made('Zebra', 'mistake'), made('Beta', 'tip'), made('Alpha'), made('Worn', 'warning', 'tip'),
        failed({ id: 'app.Broken', name: 'Broken' }),
    ];
    expect(orderClasses(classes).map(item => item.name))
        .toEqual(['Broken', 'Zebra', 'Worn', 'Alpha', 'Beta']);
    expect(orderClasses(ANSWER.classes).map(item => item.name))
        .toEqual(['Sampler', 'Cleanup', 'Collector', 'Publisher', 'Report']);
});

test('classes with one name keep a steady order', () => {
    const [first, second] = [made('Made'), { ...made('Made'), id: 'app.Made#2' }];
    expect(orderClasses([second, first]).map(item => item.id)).toEqual(['app.Made', 'app.Made#2']);
});

test('the outcome is the worst level alone', () => {
    expect(outcome(made('A', 'mistake', 'warning', 'tip'))).toEqual({ state: '1 mistake', tone: 'bad' });
    expect(outcome(made('A', 'warning', 'warning', 'tip'))).toEqual({ state: '2 warnings', tone: 'plain' });
    expect(outcome(made('A', 'tip'))).toEqual({ state: '1 tip', tone: 'moving' });
    expect(outcome(made('A'))).toEqual({ state: 'Nothing found', tone: 'moving' });
    expect(outcome(failed())).toEqual({ state: 'Cannot be described', tone: 'bad' });
});

test('the note of the page is the most important thing', () => {
    const notes = (...classes: Parameters<typeof classesNote>[0]) => classesNote(classes);
    expect(notes(sampler, made('B', 'warning'), failed())).toEqual({
        note: 'Sampler has a mistake in how it uses its template', tone: 'bad',
    });
    expect(notes(made('A', 'mistake'), made('B', 'mistake', 'mistake'))).toEqual({
        note: '2 classes have a mistake in how they use their template', tone: 'bad',
    });
    expect(notes(failed({ name: 'Worker' }), made('B', 'warning')))
        .toEqual({ note: 'Worker cannot be described', tone: 'bad' });
    expect(notes(failed(), failed())).toEqual({ note: '2 classes cannot be described', tone: 'bad' });
    expect(notes(made('A', 'warning'), made('B', 'tip'))).toEqual({ note: '1 class has a warning' });
    expect(notes(made('A', 'warning'), made('B', 'warning')))
        .toEqual({ note: '2 classes have a warning' });
    expect(notes(made('A', 'tip'), made('B'))).toEqual({ note: 'No mistakes found' });
});

test('the note of a class is its first mistake, or what it says of itself', () => {
    expect(classNote(sampler)).toEqual({ note: 'cycle() must not be overridden', tone: 'bad' });
    expect(classNote({ ...sampler, checks: [check('warning')] }))
        .toEqual({ note: 'Reads the sensors of a floor.' });
    expect(classNote(described({ doc: null }))).toEqual({ note: 'No docstring' });
    expect(classNote(failed())).toEqual({ note: 'It cannot be described', tone: 'bad' });
});

test('the kind of a class', () => {
    expect(kindOf(sampler)).toBe('Periodic agent, in a thread');
});

test('the first paragraph is one line, and the rest is left as it is', () => {
    expect(firstParagraph('Reads\nthe floor.\n\n  Then:\n\n- one')).toEqual(['Reads the floor.', '  Then:\n\n- one']);
    expect(firstParagraph('One.\n \n\nTwo.')).toEqual(['One.', 'Two.']);
    expect(firstParagraph('One.')).toEqual(['One.', '']);
    expect(firstParagraph(null)).toEqual(['', '']);
});

test('where something is written', () => {
    expect(place({ file: 'app.py', line: 3 })).toBe('app.py:3');
    expect(place({ file: 'app.py', line: null })).toBe('app.py');
    expect(place({ file: null, line: null })).toBe('');
});

const used = (...names: string[]) =>
    names.map(name => ({ name, type: 'deployment' as const, current: true }));
const old = (name: string) => ({ name, type: 'deployment' as const, current: false });
const lines = (changes: Partial<typeof ANSWER>) =>
    connections({ instance: 'x', classes: [], services: [], routes: [], ...changes })
        .map(({ route, service, workload, missing, older, entry }) =>
            [route, service, workload, entry?.name ?? '', missing && 'missing', older && 'older']
                .filter(item => item !== false));

test('a path goes from the Route to the class, the Routes first', () => {
    const classes = [
        { ...made('Alone'), workloads: used('zeta', 'alone') },
        { ...made('Api'), workloads: used('api') },
        { ...made('Inner'), workloads: used('inner') },
    ];
    expect(lines({
        classes,
        services: [{ name: 'inner', workload: 'inner' }, { name: 'front', workload: 'api' }],
        routes: [{ address: '/status', service: 'front', capabilities: ['status'] }],
    })).toEqual([
        ['/status', 'front', 'api', 'Api'],
        ['', 'inner', 'inner', 'Inner'],
        ['', '', 'alone', 'Alone'],
        ['', '', 'zeta', 'Alone'],
    ]);
});

test('two Routes to a Service are two paths', () => {
    const routes = ['/a', '/b'].map(address => ({ address, service: 'front', capabilities: [] }));
    expect(lines({
        classes: [{ ...made('Api'), workloads: used('api') }],
        services: [{ name: 'front', workload: 'api' }], routes,
    })).toEqual([['/a', 'front', 'api', 'Api'], ['/b', 'front', 'api', 'Api']]);
});

test('a path that leads nowhere says where it breaks', () => {
    expect(lines({
        services: [{ name: 'front', workload: 'gone' }],
        routes: [{ address: '/lost', service: 'ghost', capabilities: [] }],
    })).toEqual([
        ['/lost', 'No Service', '', '', 'missing'],
        ['', 'front', 'No workload', '', 'missing'],
    ]);
});

test('during a rollout the older class has a row of its own, after the new one', () => {
    const classes = [
        { ...made('Before'), workloads: [old('api')] },
        { ...made('After'), workloads: used('api') },
    ];
    expect(lines({ classes, services: [{ name: 'front', workload: 'api' }] })).toEqual([
        ['', 'front', 'api', 'After'],
        ['', 'front', 'api', 'Before', 'older'],
    ]);
    expect(lines({ classes })).toEqual([['', '', 'api', 'After'], ['', '', 'api', 'Before', 'older']]);
});

test('the class of a workload is the one it has now', () => {
    const classes = [
        { ...made('Before'), workloads: [old('api')] },
        { ...made('After'), workloads: used('api') },
    ];
    const answer = { ...ANSWER, classes };
    expect(currentClass(answer, 'api')?.name).toBe('After');
    expect(currentClass(answer, 'ghost')).toBeUndefined();
    expect(currentClass(undefined, 'api')).toBeUndefined();
});

test('the Routes that open a capability', () => {
    const entry = { ...made('Api'), workloads: [...used('api'), old('other')] };
    const answer = {
        ...ANSWER, classes: [entry],
        services: [{ name: 'front', workload: 'api' }, { name: 'back', workload: 'ghost' }],
        routes: [
            { address: '/status', service: 'front', capabilities: ['status', 'state'] },
            { address: 'api.localhost', service: 'front', capabilities: ['status'] },
            { address: '/ghost', service: 'back', capabilities: ['status'] },
        ],
    };
    expect(openAt(answer, entry, 'status')).toEqual(['/status', 'api.localhost']);
    expect(openAt(answer, entry, 'state')).toEqual(['/status']);
    expect(openAt(answer, entry, 'other')).toEqual([]);
});

test('a class is called by its name, or by its identifier when another has it too', () => {
    const two = [made('Made'), { ...made('Made'), id: 'app.Made#2' }, made('Other')];
    expect(two.map(namedAmong(two))).toEqual(['app.Made', 'app.Made#2', 'Other']);
});

test('names in a sentence', () => {
    expect([[], ['a'], ['a', 'b'], ['a', 'b', 'c']].map(listed))
        .toEqual(['', 'a', 'a and b', 'a, b and c']);
});

test('a class is called by the end of its identifier until more is known', () => {
    expect(['app.Worker', 'app.made.<locals>.Made#2', 'Ghost', ''].map(lastPart))
        .toEqual(['Worker', 'Made#2', 'Ghost', '']);
});
