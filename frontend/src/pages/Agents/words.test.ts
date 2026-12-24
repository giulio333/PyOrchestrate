import { describe, expect, test } from 'vitest';
import type { LifeCycleStep } from '../../api/types';
import { ANSWER, described, failed, sampler } from './fake';
import {
    agentHref, classesNote, classNote, connections, currentClass, firstParagraph, kindOf, lastPart,
    isRunning, lifeGroups, listed, loopReplaced, namedAmong, notYet, openAt, orderClasses, outcome,
    place, said, signMeans,
} from './words';
import { live, workload } from '../../timeline/fake';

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

/** Two versions of a class with one name: a rollout from the first to the second. */
const versions = () => {
    const before = { ...made('Worker'), id: 'v1.Worker', workloads: [old('api')] };
    const after = { ...made('Worker'), id: 'v2.Worker', workloads: used('api') };
    return { before, after, answer: { ...ANSWER, classes: [before, after] } };
};
const agent = (revision: number, changes = {}) =>
    ({ ...live(`api-${revision}`, 'api'), class_name: 'Worker', revision, ...changes });
const api = (...revisions: number[]) => workload('api', {
    template_revision: 2, instance_revisions: revisions.map(revision => ({ revision, instances: 1 })),
});

test('a class runs when an agent of it does', () => {
    const entry = { ...made('Worker'), workloads: used('api') };
    const answer = { ...ANSWER, classes: [entry] };
    const runs = (...agents: ReturnType<typeof agent>[]) =>
        isRunning(answer, entry, { agents, workloads: [api(1)] });
    expect(runs(agent(2))).toBe(true);
    // An older revision, which has the same class with another configuration.
    expect(runs(agent(1))).toBe(true);
    expect(runs(agent(2, { alive: false }))).toBe(false);
    expect(runs(agent(2, { class_name: 'Other' }))).toBe(false);
    expect(runs(agent(2, { workload: 'other' }))).toBe(false);
    expect(runs()).toBe(false);
});

test('of two classes with one name, each runs with the agents of its revision', () => {
    const { before, after, answer } = versions();
    const runs = (...agents: ReturnType<typeof agent>[]) => [before, after]
        .map(entry => isRunning(answer, entry, { agents, workloads: [api(1, 2)] }));
    expect(runs(agent(1))).toEqual([true, false]);
    expect(runs(agent(1), agent(2))).toEqual([true, true]);
    expect(runs(agent(2))).toEqual([false, true]);
});

test('a class that no replica has yet is waiting for its rollout', () => {
    const { before, after, answer } = versions();
    expect(notYet(answer, after, api(1))).toBe(true);
    expect(notYet(answer, after, api(1, 2))).toBe(false);
    expect(notYet(answer, before, api(1))).toBe(false);
    // Nothing older is there: it is only starting, or has no replicas.
    expect(notYet({ ...answer, classes: [after] }, after, api())).toBe(false);
});

test('a mistake that replaces the loop of the template leaves it unknown', () => {
    expect(loopReplaced(sampler)).toBe(true);
    expect(loopReplaced(made('A', 'mistake'))).toBe(false);
    const works = { ...sampler, checks: [{ ...sampler.checks[0]!, level: 'warning' as const }] };
    expect(loopReplaced(works)).toBe(false);
});

test('what the docstring of a method says, and what PyOrchestrate says of it', () => {
    const step = (name: string) => sampler.life_cycle.find(item => item.name === name)!;
    const runner = step('runner');
    const { summary } = step('setup');
    expect(said(step('setup'), 'thread')).toEqual({ doc: null, besides: summary });
    expect(said(runner, 'thread')).toEqual({ doc: 'Read every sensor once.', besides: '' });
    const bare = { ...runner, method: { ...runner.method!, doc: null } };
    expect(said(bare, 'thread')).toEqual({ doc: null, besides: runner.summary });
    // Nobody is told to write what is written.
    expect(summary).toContain('Override it to');
    expect(said({ ...bare, name: 'setup', summary }, 'thread').besides).toBe('Creates the timer.');
    expect(said({ ...bare, status: 'forbidden' }, 'thread'))
        .toEqual({ doc: null, besides: runner.summary });
    // Where it runs is a surprise, whatever its author wrote.
    const stop = { ...runner, name: 'on_stop', summary: 'On a copy.' };
    expect(said(stop, 'process')).toEqual({ doc: 'Read every sensor once.', besides: 'On a copy.' });
    expect(said(stop, 'thread')).toEqual({ doc: 'Read every sensor once.', besides: '' });
});

describe('the methods of a life', () => {
    const [setup, cycle, runner, stop, close] = sampler.life_cycle as
        [LifeCycleStep, LifeCycleStep, LifeCycleStep, LifeCycleStep, LifeCycleStep];

    test('are those that are written and those that can be, each in the order they run', () => {
        expect(lifeGroups(sampler.life_cycle)).toEqual([
            { title: 'Used by this agent', steps: [cycle, runner] },
            { title: 'You can also write', steps: [setup, stop, close] },
        ]);
    });

    test('are one group when all of them are written, or none', () => {
        const written = (step: LifeCycleStep) => ({ ...step, status: 'written' as const });
        const all = [setup, runner, stop, close].map(written);
        expect(lifeGroups(all)).toEqual([{ title: 'Used by this agent', steps: all }]);
        expect(lifeGroups([setup, stop])).toEqual([{ title: 'You can write', steps: [setup, stop] }]);
    });

    test('tell apart one that has to be written', () => {
        const missing = { ...runner, status: 'template' as const, method: null };
        expect(lifeGroups([setup, missing, stop])).toEqual([
            { title: 'Still to write', steps: [missing] },
            { title: 'You can also write', steps: [setup, stop] },
        ]);
    });
});

test('what the sign of a method means', () => {
    const [setup, cycle, runner] = sampler.life_cycle as
        [LifeCycleStep, LifeCycleStep, LifeCycleStep];
    expect(signMeans(runner, true)).toBe('Written in the code, and running now');
    expect(signMeans(runner, false)).toBe('Written in the code');
    expect(signMeans(setup, false)).toBe("Not written: the template's own is used");
    expect(signMeans(setup, true)).toBe("Not written: the template's own is running");
    expect(signMeans({ ...runner, status: 'template' }, false)).toBe('Required, and not written');
    expect(signMeans(cycle, false)).toBe('Written in the code, where it must not be');
});
