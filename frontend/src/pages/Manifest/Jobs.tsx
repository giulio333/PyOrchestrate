// The Jobs: which agent, when they start, how many attempts, and with what configuration.
// Those that only the program manages come last, each with the button that takes it over.
import { useEffect, useRef } from 'react';
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import { focusLost } from '../focus';
import pages from '../Overview.module.css';
import { Adder } from './Adder';
import { DependsOn } from './Dependencies';
import { Description } from './Description';
import { isOnlyDrafted } from './draft';
import { jobAttempts, lookUp, removeJob, setString, setText } from './edits';
import { placeOf } from './entries';
import styles from './Manifest.module.css';
import { Action, Controls, InCode, Resource, Row, Section, SwitchField, TextField } from './Parts';
import { AgentField, options, Settings } from './Settings';
import { ofJob } from './summaries';
import { useDraft } from './useDraft';
import type { Whereabouts } from './whereabouts';
import { codeJobs, jobState, namesInUse, wasHint } from './words';

const STARTS = [{ value: 'auto', label: 'Automatic' }, { value: 'manual', label: 'Manual' }];

const startOf = (item: { start?: unknown }) => String(item.start ?? 'auto');
const attemptsOf = (item: { maxAttempts?: unknown }) => String(item.maxAttempts ?? 1);
/** As the form calls it, or what a person wrote. */
const startWord = (start: string) => STARTS.find(({ value }) => value === start)?.label ?? start;

function Job({ live, view, name, workload }: {
    live: ManifestState; view: ManifestView; name: string; workload?: Workload;
}) {
    const { store, state } = useDraft();
    // Taken over from the program, which goes on with it.
    const stays = isOnlyDrafted(state, name) && lookUp(state.opened, name) !== undefined;
    const item = lookUp(view.jobs, name) ?? {};
    const old = lookUp(live.view.jobs, name);
    const [start, attempts] = [startOf(item), attemptsOf(item)];
    const path = (field: string) => ['jobs', name, field];
    const of = { live, view, section: 'jobs', name } as const;
    return (
        <Resource name={name} summary={ofJob(item)} place={placeOf('jobs', name)}
            state={workload && jobState(workload)} action={(
                <Action name={`Remove Job ${name}`}
                    onPress={() => void store.edit(removeJob(name, stays))}>
                    Remove Job
                </Action>
            )}>
            <Description {...of} />
            <AgentField {...of} />
            <Row>
                <SwitchField path={path('start')} label="Start" name={`${name} start`} value={start}
                    options={STARTS} build={chosen => () => [setString(path('start'), chosen)]}
                    hint={wasHint(old && startWord(startOf(old)), startWord(start))} />
            </Row>
            <Row>
                <TextField path={path('maxAttempts')} label="Attempts" name={`${name} attempts`}
                    value={attempts} numeric build={text => jobAttempts(name, text)}
                    hint={wasHint(old && attemptsOf(old), attempts)} />
            </Row>
            <DependsOn {...of} />
            <Settings {...of} />
        </Resource>
    );
}

/** One of the program: how it is doing, and its button. */
function CodeJob({ job, onEdit }: { job: Workload; onEdit: (name: string) => void }) {
    const { name } = job;
    const opening = lookUp(useDraft().state.opening, name);
    const failed = opening?.failed;
    return (
        <InCode name={name} error={failed} beside={(
            <Action name={`Manage Job ${name} here`} blocked={opening && failed === undefined}
                onPress={() => onEdit(name)}>
                Manage here
            </Action>
        )}>
            {jobState(job)}
        </InCode>
    );
}

/** Once the Job that Edit brings is drawn, the page goes to it, unless its reader has left. */
function useEdit(view: ManifestView, whereabouts: Whereabouts) {
    const { store } = useDraft();
    const wanted = useRef<string | null>(null);
    useEffect(() => {
        const name = wanted.current;
        if (name === null || !lookUp(view.jobs, name)) return;
        wanted.current = null;
        // Its button had the focus, and is gone.
        if (focusLost()) whereabouts.go(placeOf('jobs', name));
    });
    return async (name: string) => {
        wanted.current = name;
        const done = await store.openJob(name);
        if (!done && wanted.current === name) wanted.current = null;
    };
}

export function Jobs({ live, view, workloads, whereabouts }: {
    live: ManifestState; view: ManifestView; workloads: Workload[]; whereabouts: Whereabouts;
}) {
    const { store, state } = useDraft();
    const agents = Object.keys(live.agents);
    const jobs = new Map(workloads.filter(item => item.workload_type === 'job')
        .map(item => [item.name, item]));
    const others = codeJobs(state, workloads);
    const edit = useEdit(view, whereabouts);
    return (
        <Section title="Jobs" place={placeOf('jobs')}>
            {Object.keys(view.jobs ?? {}).map(name => (
                <Job key={name} live={live} view={view} name={name} workload={jobs.get(name)} />
            ))}
            {agents.length ? (
                <Adder title="New Job" label="Add Job"
                    parts={[{ label: 'Name', name: 'New Job name' },
                        { label: 'Agent', name: 'New Job agent', options: options(agents) }]}
                    taken={now => namesInUse(store.state, now, workloads)}
                    add={(name, agent) => () => [
                        setString(['jobs', name!, 'agent'], agent!),
                        setText(['jobs', name!, 'maxAttempts'], '1'),
                        setString(['jobs', name!, 'start'], 'auto'),
                    ]} />
            ) : <p className={pages.hint}>No agent class is available to add a Job.</p>}
            {others.length > 0 && (
                <div className={styles.others}>
                    <h3>Set in code</h3>
                    <p className={pages.hint}>
                        Your program applied these Jobs. The manifest leaves them alone until
                        you choose to manage one here.
                    </p>
                    <Controls>
                        {others.map(job => (
                            <CodeJob key={job.name} job={job} onEdit={name => void edit(name)} />
                        ))}
                    </Controls>
                </div>
            )}
        </Section>
    );
}
