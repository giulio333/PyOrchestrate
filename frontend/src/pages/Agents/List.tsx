// The classes in use, how they are reached and what the orchestrator is set to.
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { useStatus } from '../../api/queries';
import type { EngineState } from '../../api/state';
import type { ClassEntry, ClassesAnswer, EngineStatus } from '../../api/types';
import { Headline } from '../../ui/Headline';
import { WorkloadRow } from '../../ui/WorkloadRow';
import { HowToStart } from '../HowToStart';
import { aloneAmong, useMorph } from '../morph';
import pages from '../Overview.module.css';
import workload from '../Workload.module.css';
import styles from './Agents.module.css';
import {
    agentHref, classesNote, firstParagraph, namedAmong, orderClasses, outcome,
} from './words';

export function ClassRow({ entry, name, alone }: {
    entry: ClassEntry;
    name: string;
    /** Its name may turn into the title of its page: no other has it in another case. */
    alone: boolean;
}) {
    const href = agentHref(entry.id);
    const morph = useMorph(href, alone);
    const words = entry.error === null ? {
        chip: `${entry.template}, ${entry.runs_in}`, detail: firstParagraph(entry.doc)[0],
    } : { detail: entry.id };
    return <WorkloadRow name={name} href={href} morph={morph} {...words} {...outcome(entry)} />;
}

function Classes({ classes }: { classes: ClassEntry[] }) {
    const alone = aloneAmong(classes.map(({ id }) => ({ name: id })));
    const named = namedAmong(classes);
    return (
        <section className={styles.first} aria-labelledby="classes">
            <h2 id="classes" className={pages.heading}>Classes</h2>
            <div className={pages.rows}>
                {orderClasses(classes).map(entry => (
                    <ClassRow key={entry.id} entry={entry} name={named(entry)}
                        alone={alone(entry.id)} />
                ))}
            </div>
        </section>
    );
}

const seconds = (value: number | undefined) => value !== undefined && `${value} s`;

/** Each setting with what to write, false for one that is not told. */
const settingsOf = (status: EngineStatus): [string, string | false][] => [
    ['Run mode', status.run_mode ?? false],
    ['Commands', status.allowed ?? false],
    ['Gateway', status.gateway === null ? 'Off' : status.gateway ?? false],
    ['Start timeout', seconds(status.agent_start_timeout)],
    ['Stop timeout', seconds(status.agent_stop_timeout)],
    ['Ready after', seconds(status.min_ready_time)],
    ['Event history', status.history_max_events !== undefined
        && [`${status.history_max_events} events`, status.history_max_calls !== undefined
            && `${status.history_max_calls} calls`].filter(Boolean).join(', ')],
];

function Orchestrator({ data }: { data: EngineState }) {
    const status = useStatus(data.instance);
    const settings = settingsOf(status ?? {}).filter(([, value]) => value !== false);
    return (
        <section aria-labelledby="orchestrator">
            <h2 id="orchestrator" className={pages.heading}>Orchestrator</h2>
            <dl className={workload.settings}>
                <div>
                    <dt>Worker slots</dt>
                    <dd>{data.slots.used} of {data.slots.total} in use</dd>
                </div>
                {settings.map(([label, value]) => (
                    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
                ))}
            </dl>
            <Link className={workload.edit} to="/manifest">Edit in the manifest</Link>
            {settings.length > 0 && (
                <p className={workload.why}>
                    Only the worker slots can be changed while it runs. The rest is set
                    when it starts.
                </p>
            )}
        </section>
    );
}

export function List({ data, answer, error }: {
    data: EngineState;
    /** Without it, and without an error, the classes are being read. */
    answer?: ClassesAnswer;
    /** Why there are no classes to show. */
    error?: string;
}) {
    const classes = answer?.classes ?? [];
    let fact = 'Reading the classes';
    let below: ReactNode = null;
    if (error !== undefined) {
        fact = 'The classes cannot be shown';
        below = <p className={pages.hint}>{error}</p>;
    } else if (answer && !classes.length) {
        fact = 'No class in use';
        below = <HowToStart />;
    } else if (answer) {
        fact = `${classes.length} ${classes.length === 1 ? 'class' : 'classes'} in use`;
        below = (
            <>
                <Classes classes={classes} />
                <p className={styles.map}>
                    <Link className={workload.edit} to="/map">See how they are connected</Link>
                </p>
            </>
        );
    }
    return (
        <div className={pages.columns}>
            <main>
                <Headline title="Agents" {...(classes.length ? classesNote(classes) : {})}>
                    {fact}
                </Headline>
                {below}
            </main>
            <aside className={pages.aside}><Orchestrator data={data} /></aside>
        </div>
    );
}
