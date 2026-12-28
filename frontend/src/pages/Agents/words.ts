// What the Agents pages say of the classes, and in which order.
import type { EngineState } from '../../api/state';
import type {
    Check, ClassEntry, ClassesAnswer, DescribedClass, LifeCycleStep, UsedBy, Workload,
} from '../../api/types';
import type { Note } from '../headline';

export const agentHref = (id: string) => `/agents/${encodeURIComponent(id)}`;

/** What a class is called before anything is known of it but its identifier. */
export const lastPart = (id: string) => id.split('.').at(-1)!;

/** `a`, `a and b`, `a, b and c`. */
export const listed = (items: string[]) => (items.length < 2 ? items.join('')
    : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`);

const LEVELS = ['mistake', 'warning', 'tip'] as const;

const has = (entry: ClassEntry, level: Check['level']) =>
    entry.error === null && entry.checks.some(check => check.level === level);

function rank(entry: ClassEntry): number {
    if (entry.error !== null || has(entry, 'mistake')) return 0;
    return has(entry, 'warning') ? 1 : 2;
}

const byText = (a: string, b: string) => a.localeCompare(b, 'en');

/** What is wrong first, then what may be, then the rest; each by name. */
export function orderClasses(classes: ClassEntry[]): ClassEntry[] {
    return [...classes].sort((a, b) =>
        rank(a) - rank(b) || byText(a.name, b.name) || byText(a.id, b.id));
}

/** What to call each class: its name, unless another of them has it too. */
export function namedAmong(classes: ClassEntry[]): (entry: ClassEntry) => string {
    const names = classes.map(entry => entry.name);
    return ({ name, id }) => (names.indexOf(name) === names.lastIndexOf(name) ? name : id);
}

/** The worst that was found in a class; `moving` is the quietest tone. */
export function outcome(entry: ClassEntry): { state: string; tone: 'bad' | 'plain' | 'moving' } {
    if (entry.error !== null) return { state: 'Cannot be described', tone: 'bad' };
    const worst = LEVELS.find(level => has(entry, level));
    if (!worst) return { state: 'Nothing found', tone: 'moving' };
    const count = entry.checks.filter(check => check.level === worst).length;
    const tone = { mistake: 'bad', warning: 'plain', tip: 'moving' } as const;
    return { state: `${count} ${worst}${count === 1 ? '' : 's'}`, tone: tone[worst] };
}

/** The one line under the title of Agents. */
export function classesNote(classes: ClassEntry[]): Note {
    const wrong = classes.filter(entry => has(entry, 'mistake'));
    if (wrong.length) {
        const note = wrong.length === 1
            ? `${wrong[0]!.name} has a mistake in how it uses its template`
            : `${wrong.length} classes have a mistake in how they use their template`;
        return { note, tone: 'bad' };
    }
    const unknown = classes.filter(entry => entry.error !== null);
    if (unknown.length) {
        const who = unknown.length === 1 ? unknown[0]!.name : `${unknown.length} classes`;
        return { note: `${who} cannot be described`, tone: 'bad' };
    }
    const count = classes.filter(entry => has(entry, 'warning')).length;
    if (count) return { note: `${count} ${count === 1 ? 'class has' : 'classes have'} a warning` };
    return { note: 'No mistakes found' };
}

/** The first paragraph of a docstring on one line, and the rest as it is. */
export function firstParagraph(doc: string | null): [string, string] {
    const [first = '', ...rest] = (doc ?? '').split(/\n(?:[^\S\n]*\n)+/);
    const after = (doc ?? '').slice(first.length).replace(/^(?:[^\S\n]*\n)+/, '');
    return [first.replace(/\s+/g, ' ').trim(), rest.length ? after : ''];
}

export type Line = { text: string; under: Line[] };

/** The lines of a docstring, each under the one it is indented from. */
export function outline(text: string): Line[] {
    const top: Line[] = [];
    const open: { indent: number; under: Line[] }[] = [{ indent: -1, under: top }];
    let blank = 0;
    for (const line of text.split('\n')) {
        const words = line.trim();
        if (!words) {
            blank += 1;
            continue;
        }
        const indent = line.length - line.trimStart().length;
        while (open.length > 1 && open.at(-1)!.indent >= indent) open.pop();
        const beside = open.at(-1)!.under;
        // An empty line goes with what comes after it.
        for (; blank; blank -= 1) beside.push({ text: '', under: [] });
        const next: Line = { text: words, under: [] };
        beside.push(next);
        open.push({ indent, under: next.under });
    }
    return top;
}

const MARKED = /(?::[a-z:]+:)?(?<!`)(``?)(?!`)([^`]+)\1(?!`)/g;

/** A line, with what reStructuredText or Markdown mark as code set apart. */
export function spans(line: string): (string | { code: string })[] {
    const parts: (string | { code: string })[] = [];
    let after = 0;
    for (const found of line.matchAll(MARKED)) {
        if (found.index > after) parts.push(line.slice(after, found.index));
        parts.push({ code: found[2]! });
        after = found.index + found[0].length;
    }
    if (after < line.length) parts.push(line.slice(after));
    return parts;
}

/** The one line under the title of a class. */
export function classNote(entry: ClassEntry): Note {
    if (entry.error !== null) return { note: 'It cannot be described', tone: 'bad' };
    const mistake = entry.checks.find(check => check.level === 'mistake');
    if (mistake) return { note: mistake.title, tone: 'bad' };
    return { note: firstParagraph(entry.doc)[0] || 'No docstring' };
}

export const kindOf = ({ template, runs_in }: DescribedClass) =>
    `${template} agent, in a ${runs_in}`;

export function place({ file, line }: { file: string | null; line: number | null }): string {
    return file === null ? '' : line === null ? file : `${file}:${line}`;
}

/** One way to a class, from the outside in; what there is not is empty. */
export interface Connection {
    route: string;
    service: string;
    workload: string;
    /** It leads nowhere, and the last name says so. */
    missing: boolean;
    /** What to say of a class that another is taking the place of. */
    older: string | false;
    entry?: ClassEntry;
}

interface Use extends UsedBy { entry: ClassEntry }

/** A Job has no rollout: what it was edited from is what its open run goes on with. */
const olderWord = (type: UsedBy['type']) =>
    (type === 'job' ? 'In the current run' : 'Older revision');

/** Every workload with its classes, the one it has now first. */
const uses = (classes: ClassEntry[]): Use[] => classes
    .flatMap(entry => entry.workloads.map(used => ({ ...used, entry })))
    .sort((a, b) => byText(a.name, b.name) || Number(b.current) - Number(a.current));

/** Route → Service → workload → class: the Routes first, then what has none. */
export function connections({ classes, services, routes }: ClassesAnswer): Connection[] {
    const all = uses(classes);
    const ends = (route: string, service: string, found: Use[]) => found.map(
        ({ name, type, current, entry }): Connection => ({
            route, service, workload: name, missing: false,
            older: !current && olderWord(type), entry,
        }));
    const nowhere = (route: string, service: string, workload: string): Connection =>
        ({ route, service, workload, missing: true, older: false });
    const through = (route: string, { name, workload }: { name: string; workload: string }) => {
        const found = ends(route, name, all.filter(item => item.name === workload));
        return found.length ? found : [nowhere(route, name, 'No workload')];
    };
    const routed = routes.flatMap(({ address, service }) => {
        const found = services.find(item => item.name === service);
        return found ? through(address, found) : [nowhere(address, 'No Service', '')];
    });
    const reached = new Set(routes.map(item => item.service));
    const served = new Set(services.map(item => item.workload));
    return [
        ...routed,
        ...services.filter(item => !reached.has(item.name)).flatMap(item => through('', item)),
        ...ends('', '', all.filter(item => !served.has(item.name))),
    ];
}

/** The class a workload has now, not the one a rollout is replacing. */
export function currentClass(
    answer: ClassesAnswer | undefined, workload: string,
): ClassEntry | undefined {
    return answer?.classes.find(entry =>
        entry.workloads.some(used => used.current && used.name === workload));
}

/** The other classes of a workload with the name of this one: a rollout between versions. */
const sharesName = ({ classes }: ClassesAnswer, entry: ClassEntry, workload: string) =>
    classes.some(other => other !== entry && other.name === entry.name
        && other.workloads.some(used => used.name === workload));

/** Whether an agent of the class is running. Agents tell the name of theirs alone. */
export function isRunning(
    answer: ClassesAnswer, entry: ClassEntry,
    { agents, workloads }: Pick<EngineState, 'agents' | 'workloads'>,
): boolean {
    return agents.some(({ alive, class_name, workload, revision }) => {
        const used = entry.workloads.find(item => item.name === workload);
        if (!alive || !used || class_name !== entry.name) return false;
        if (!sharesName(answer, entry, used.name)) return true;
        const last = workloads.find(item => item.name === used.name)?.template_revision;
        return used.current === (revision === last);
    });
}

/** Whether the replicas of a workload are all of the class that this one is to replace. */
export function notYet({ classes }: ClassesAnswer, entry: ClassEntry, workload: Workload): boolean {
    const { name, template_revision, instance_revisions } = workload;
    const is = (item: ClassEntry, current: boolean) =>
        item.workloads.some(used => used.name === name && used.current === current);
    return is(entry, true) && classes.some(other => is(other, false))
        && !instance_revisions.some(({ revision }) => revision === template_revision);
}

/** What to say of the class in a workload that is moving from one to another. */
export function revisionWord(
    answer: ClassesAnswer, entry: ClassEntry, workload: Workload,
): string | undefined {
    const used = entry.workloads.find(item => item.name === workload.name);
    if (used && !used.current) return olderWord(workload.workload_type);
    if (!notYet(answer, entry, workload)) return undefined;
    return workload.workload_type === 'job' ? 'For the next run' : 'Not rolled out yet';
}

/** Whether a mistake took the place of what repeats the work: nobody knows if it does. */
export const loopReplaced = ({ checks }: DescribedClass) => checks.some(
    ({ level, code }) => level === 'mistake' && code === 'final-overridden');

/** What PyOrchestrate says of a method, whatever its docstring says. */
export const explained = ({ status, summary }: LifeCycleStep): string =>
    // Its author has done what the last sentence of some tells to do.
    (status === 'written' ? summary.replace(/ Override it .*$/, '') : summary);

/** The methods written for the agent, then those that can be: each group in the order they run. */
export function lifeGroups(steps: LifeCycleStep[]): { title: string; steps: LifeCycleStep[] }[] {
    // One that must not be written is, all the same.
    const written = steps.filter(({ status }) => status !== 'template');
    const left = steps.filter(({ status }) => status === 'template');
    const missing = left.filter(({ required }) => required);
    return [
        { title: 'Used by this agent', steps: written },
        { title: 'Still to write', steps: missing },
        {
            title: written.length || missing.length ? 'You can also write' : 'You can write',
            steps: left.filter(({ required }) => !required),
        },
    ].filter(group => group.steps.length);
}

/** What the sign of a method means. */
export function signMeans({ status, required }: LifeCycleStep): string {
    if (status === 'forbidden') return 'Written in the code, where it must not be';
    if (status === 'written') return 'Written in the code';
    return required ? 'Required, and not written' : "Not written: the template's own is used";
}
