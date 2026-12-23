// The page of one workload: its runs, its replicas, and what can be changed.
import { useMemo, useState } from 'react';
import { Link, useParams, useViewTransitionState } from 'react-router';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload as Snapshot } from '../api/types';
import { arrange, collapse, type Group, type Run, visible } from '../timeline/runs';
import { Timeline } from '../timeline/Timeline';
import { Choice } from '../ui/Choice';
import { Digits } from '../ui/Digits';
import { Headline } from '../ui/Headline';
import { useReducedMotion } from '../ui/motion';
import { Controls } from './Controls';
import pages from './Overview.module.css';
import { readRun } from './reading';
import { Replicas } from './Replicas';
import { RANGES, useRange, useRuns } from './runsOfEngine';
import { workloadHref } from './search';
import { Settings } from './Settings';
import { deploymentNote, jobWords, noReplicas } from './workloadPage';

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
    const { note, tone } = job ?? deploymentNote(group, workload, now);
    return (
        <Headline title={workload.name} note={note} tone={tone} morph={morph}
            reading={read && { fact: read.agent, note: read.note, tone: read.tone }}>
            {job ? job.fact : fact(workload)}
        </Headline>
    );
}

function Loaded({ data, live, workload }: {
    data: EngineState; live: boolean; workload: Snapshot;
}) {
    const { range, choose } = useRange();
    const [read, setRead] = useState<string | null>(null);
    const runs = useRuns(data);
    const { workloads, clock } = data;
    // Arranged among all of them: a name the history has cut is told apart.
    const group = useMemo(
        () => arrange(runs, workloads).find(item => item.name === workload.name),
        [runs, workloads, workload.name]);
    const groups = useMemo(
        () => collapse(visible(group ? [group] : [], clock.engine, range.seconds)),
        [group, clock, range.seconds]);
    const run = readRun(groups, workloads, read, clock.engine);
    const isJob = workload.workload_type === 'job';
    return (
        <div className={pages.columns}>
            <main>
                <Title workload={workload} runs={runs} group={group} read={run}
                    now={clock.engine} />
                <div className={pages.range}>
                    <Choice label="Time range" options={RANGES} value={range.value}
                        onChange={choose} />
                </div>
                <Timeline groups={groups} title="Runs" workloads={workloads} clock={clock}
                    range={range.seconds} live={live} onRead={item => setRead(item?.id ?? null)} />
                <Replicas workload={workload} data={data} runs={runs} />
            </main>
            <aside className={pages.aside}>
                <Controls workload={workload} data={data} live={live} />
                {!isJob && <Settings instance={data.instance} workload={workload} />}
            </aside>
        </div>
    );
}

function Unknown({ name }: { name: string }) {
    const reduced = useReducedMotion();
    return (
        <main>
            <h1 tabIndex={-1}>There is no workload called &quot;{name}&quot;</h1>
            <p className={pages.hint}>
                <Link to="/" viewTransition={!reduced}>Overview</Link>
            </p>
        </main>
    );
}

export function Workload() {
    // A splat, because the name of a workload may hold slashes.
    const name = useParams()['*'] ?? '';
    const { data, error } = useEngine({ stats: true });
    // The Shell shows the page only with data.
    if (!data) return null;
    const workload = data.workloads.find(item => item.name === name);
    if (!workload) return <Unknown name={name} />;
    // Another workload is another page: nothing chosen or asked is carried over.
    const key = JSON.stringify([data.instance, name, workload.workload_id]);
    return <Loaded key={key} data={data} live={!error} workload={workload} />;
}
