// The page of one workload: its runs, its replicas, and what can be changed.
import { useMemo, useRef, useState } from 'react';
import { Link, useLocation, useViewTransitionState } from 'react-router';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload as Snapshot } from '../api/types';
import { arrange, collapse, type Group, type Run, visible } from '../timeline/runs';
import { Timeline } from '../timeline/Timeline';
import { Choice } from '../ui/Choice';
import { Digits } from '../ui/Digits';
import { Headline } from '../ui/Headline';
import { useReducedMotion } from '../ui/motion';
import { ProgressBar } from '../ui/ProgressBar';
import { AgentOf } from './AgentOf';
import { Controls } from './Controls';
import { useHeadingAfter } from './focus';
import { logsHref } from './Logs/filters';
import pages from './Overview.module.css';
import { readRun } from './reading';
import { Replicas } from './Replicas';
import { ReportedState } from './ReportedState';
import { RANGES, useKeptRange, useRange, useRuns } from './runsOfEngine';
import { Offered } from './OfferedSection';
import { nameIn, workloadHref } from './search';
import styles from './Workload.module.css';
import { deploymentNote, editedNote, jobWords, noReplicas } from './workloadPage';

function fact(workload: Snapshot) {
    if (noReplicas(workload)) return 'No replicas';
    const { ready, desired_replicas } = workload;
    return <><Digits value={ready} /> of <Digits value={desired_replicas ?? 0} /> ready</>;
}

function Title({ workload, runs, group, read, now }: {
    workload: Snapshot; runs: Run[]; group?: Group; now: number;
    /** The run under the pointer or the focus. */
    read: ReturnType<typeof readRun>;
}) {
    const morph = useViewTransitionState(workloadHref(workload.name));
    const job = workload.workload_type === 'job' ? jobWords(workload, runs, now) : null;
    const { note, tone, more } = job
        ? { ...job, more: undefined } : deploymentNote(group, workload, now);
    // Of its own: the note of a failure is the reason of it.
    const edited = editedNote(workload);
    return (
        <>
            <Headline title={workload.name} note={note} tone={tone} morph={morph}
                bar={job?.progress !== undefined && <ProgressBar value={job.progress} />}
                reading={read && { fact: read.agent, note: read.note, tone: read.tone }}>
                {job ? job.fact : fact(workload)}
            </Headline>
            {more && <p className={`${styles.edited} ${styles.more}`}>{more}</p>}
            {edited && <p className={styles.edited}>{edited}</p>}
            {workload.description && <p className={styles.purpose}>{workload.description}</p>}
        </>
    );
}

function Loaded({ data, live, workload }: {
    data: EngineState; live: boolean; workload: Snapshot;
}) {
    const { range, choose } = useRange();
    const [read, setRead] = useState<string | null>(null);
    const runs = useRuns(data);
    const { workloads, clock, since } = data;
    // Arranged among all of them: a name the history has cut is told apart.
    const group = useMemo(
        () => arrange(runs, workloads).find(item => item.name === workload.name),
        [runs, workloads, workload.name]);
    const groups = useMemo(
        () => collapse(visible(group ? [group] : [], clock.engine, range.seconds)),
        [group, clock, range.seconds]);
    const run = readRun(groups, workloads, read, clock.engine);
    // Removed or replaced, the page goes with whatever control had the focus.
    const page = useRef<HTMLDivElement>(null);
    useHeadingAfter(page);
    return (
        <div ref={page} className={pages.columns}>
            <main>
                <Title workload={workload} runs={runs} group={group} read={run}
                    now={clock.engine} />
                <div className={styles.above}>
                    <Choice label="Time range" options={RANGES} value={range.value}
                        onChange={choose} />
                    <Link className={styles.edit} to={logsHref({ workload: workload.name })}>
                        Logs
                    </Link>
                </div>
                <Timeline groups={groups} title="Runs" workloads={workloads} clock={clock}
                    since={since}
                    range={range.seconds} live={live} onRead={item => setRead(item?.id ?? null)} />
                <Replicas workload={workload} data={data} runs={runs} />
                <ReportedState workload={workload} data={data} />
                <Offered data={data} workload={workload} />
            </main>
            <aside className={pages.aside}>
                <Controls workload={workload} data={data} live={live} />
                <AgentOf data={data} workload={workload} />
            </aside>
        </div>
    );
}

function Unknown({ name }: { name: string }) {
    const reduced = useReducedMotion();
    const kept = useKeptRange();
    // The workload may be created again under the focus.
    const page = useRef<HTMLElement>(null);
    useHeadingAfter(page);
    return (
        <main ref={page}>
            <h1 tabIndex={-1}>There is no workload called &quot;{name}&quot;</h1>
            <p className={pages.hint}>
                <Link to={kept('/')} viewTransition={!reduced}>Overview</Link>
            </p>
        </main>
    );
}

export function Workload() {
    // The route also matches `/workloads`, without a name.
    const { name, readable } =
        nameIn(useLocation().pathname, 'workloads') ?? { name: '', readable: false };
    const { data, error } = useEngine(
        { stats: true, connections: true, reported: true });
    // The Shell shows the page only with data.
    if (!data) return null;
    const workload = readable ? data.workloads.find(item => item.name === name) : undefined;
    if (!workload) return <Unknown name={name} />;
    // Another workload is another page: nothing chosen or asked is carried over.
    const key = JSON.stringify([data.instance, name, workload.workload_id]);
    return <Loaded key={key} data={data} live={!error} workload={workload} />;
}
