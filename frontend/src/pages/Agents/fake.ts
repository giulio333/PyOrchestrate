// The classes of the tests: the recorded ones, and others made from them.
import classes from '../../api/fixtures/agent-classes.json';
import type { ClassesAnswer, DescribedClass, FailedClass } from '../../api/types';

export const ANSWER = classes.body as ClassesAnswer;

export const sampler = ANSWER.classes.find(item => item.name === 'Sampler') as DescribedClass;

export const described = (changes: Partial<DescribedClass> = {}): DescribedClass =>
    ({ ...sampler, checks: [], ...changes });

export const failed = (changes: Partial<FailedClass> = {}): FailedClass => ({
    id: 'app.Broken', name: 'Broken', module: 'app', error: 'ValueError',
    workloads: [{ name: 'broken', type: 'deployment', current: true }], ...changes,
});
