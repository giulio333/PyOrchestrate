// The page of one agent class: how it is made, what to correct and what uses it.
import { useMemo, useRef } from 'react';
import { useViewTransitionState } from 'react-router';
import type { EngineState } from '../../api/state';
import type { ClassEntry, ClassesAnswer, UsedBy } from '../../api/types';
import { arrange } from '../../timeline/runs';
import { Headline } from '../../ui/Headline';
import { useHeadingAfter } from '../focus';
import { openFailure } from '../headline';
import { aloneAmong } from '../morph';
import pages from '../Overview.module.css';
import { useRuns } from '../runsOfEngine';
import workload from '../Workload.module.css';
import { Deployment, Job } from '../Workloads';
import styles from './Agents.module.css';
import { Checks } from './Checks';
import { Doc } from './Doc';
import { LifeCycle } from './LifeCycle';
import { Attributes, Capabilities, Methods, Settings } from './Parts';
import { agentHref, classNote, kindOf, lastPart, namedAmong, place } from './words';

function UsedBy({ used, data }: { used: UsedBy[]; data: EngineState }) {
    const runs = useRuns(data);
    const { workloads, clock } = data;
    const failing = useMemo(
        () => openFailure(workloads, arrange(runs, workloads), clock.engine)?.name,
        [runs, workloads, clock]);
    const alone = aloneAmong(workloads);
    const rows = used.map(({ name, type, current }) => {
        const item = workloads.find(other => other.name === name);
        // Removed since the classes were read, which they are about to be again.
        if (!item) return null;
        const shared = {
            workload: item, alone: alone(name), chip: current ? undefined : 'Older revision',
            // The title of this page is what turns into the one of the next.
            pressed: true,
        };
        return type === 'job'
            ? <Job key={name} {...shared} runs={runs} now={clock.engine} />
            : <Deployment key={name} {...shared} failing={failing === name} />;
    });
    return (
        <section aria-labelledby="used-by">
            <h2 id="used-by" className={pages.heading}>Used by</h2>
            <div className={pages.rows}>{rows}</div>
        </section>
    );
}

function Identity({ entry }: { entry: ClassEntry }) {
    const known = entry.error === null ? entry : null;
    const facts: [string, string[]][] = [
        ['Module', [entry.module]],
        ['File', known?.file ? [place(known)] : []],
        ['Extends', known?.bases ?? []],
        ['Plugins', known?.plugins.map(({ name, type }) => (type ? `${name}, ${type}` : name)) ?? []],
    ];
    return (
        <section aria-labelledby="class">
            <h2 id="class" className={pages.heading}>Class</h2>
            <dl className={workload.settings}>
                {facts.filter(([, values]) => values.length).map(([label, values]) => (
                    <div key={label}>
                        <dt>{label}</dt>
                        {/* One to a line: the style keeps the ends of the lines. */}
                        <dd>{values.join('\n')}</dd>
                    </div>
                ))}
            </dl>
        </section>
    );
}

function Body({ answer, entry, data }: {
    answer: ClassesAnswer; entry: ClassEntry; data: EngineState;
}) {
    if (entry.error !== null) {
        return (
            <p className={pages.hint}>
                This class cannot be described ({entry.error}). The log of the orchestrator
                says why.
            </p>
        );
    }
    // With the template's own method replaced, nobody knows what the agent repeats.
    const replaced = entry.checks.some(
        check => check.level === 'mistake' && check.code === 'final-overridden');
    const on = !replaced && data.agents.some(agent =>
        agent.alive && agent.class_name === entry.name
        && entry.workloads.some(used => used.name === agent.workload));
    // Under the title there is its first paragraph, unless a mistake took its place.
    const told = classNote(entry).tone !== 'bad';
    return (
        <>
            <div className={styles.about}>
                <Doc doc={entry.doc} of={entry.name} told={told} />
            </div>
            <LifeCycle entry={entry} on={on} />
            <Capabilities answer={answer} entry={entry} />
            <Methods methods={entry.methods} />
            <Settings settings={entry.settings} />
            <Attributes attributes={entry.attributes} />
        </>
    );
}

export function Class({ id, answer, error, data }: {
    id: string;
    /** Without it, and without an error, the classes are being read. */
    answer?: ClassesAnswer;
    /** Why there is nothing to show of it. */
    error?: string;
    data: EngineState;
}) {
    const entry = answer?.classes.find(item => item.id === id);
    const morph = useViewTransitionState(agentHref(id));
    // No longer in use, the page goes with whatever had the focus.
    const page = useRef<HTMLDivElement>(null);
    useHeadingAfter(page);
    let fact = 'Reading the class';
    if (error !== undefined) fact = 'The class cannot be shown';
    else if (entry) fact = entry.error === null ? kindOf(entry) : 'Agent class';
    return (
        <div ref={page} className={pages.columns}>
            <main>
                <Headline title={entry ? namedAmong(answer!.classes)(entry) : lastPart(id)}
                    {...(entry ? classNote(entry) : {})} morph={morph}>
                    {fact}
                </Headline>
                {error !== undefined && <p className={pages.hint}>{error}</p>}
                {entry && <Body answer={answer!} entry={entry} data={data} />}
            </main>
            {entry && (
                <aside className={pages.aside}>
                    {entry.error === null && <Checks checks={entry.checks} />}
                    <UsedBy used={entry.workloads} data={data} />
                    <Identity entry={entry} />
                </aside>
            )}
        </div>
    );
}
