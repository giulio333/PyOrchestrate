// The first page: what runs, what failed and what is changing.
import { useMemo, useState } from 'react';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import { arrange, collapse, visible } from '../timeline/runs';
import { Timeline } from '../timeline/Timeline';
import { Choice } from '../ui/Choice';
import { time } from '../ui/format';
import { openFailure } from './headline';
import { LatestEvents } from './LatestEvents';
import { aloneAmong } from './morph';
import styles from './Overview.module.css';
import { OverviewHeadline } from './OverviewHeadline';
import { RANGES, useRange, useRuns } from './runsOfEngine';
import { TimelineName } from './TimelineName';
import { Workloads } from './Workloads';

function NoWorkloads() {
    return (
        <main>
            <OverviewHeadline count={null} />
            <p className={styles.hint}>
                One appears when the orchestrator is given a Deployment or a Job, from your
                code or from a file written in <a href="/manifest">Manifest</a>.
            </p>
        </main>
    );
}

function Loaded({ data, live }: { data: EngineState; live: boolean }) {
    const { range, choose } = useRange();
    const [read, setRead] = useState<string | null>(null);
    const runs = useRuns(data);
    // The name pressed over the lines; else the row is what moves.
    const [pressed, setPressed] = useState<string | null>(null);
    const { workloads, clock, since } = data;
    const now = clock.engine;
    // Once per reading, not at every hover.
    const rows = useMemo(() => arrange(runs, workloads), [runs, workloads]);
    const failure = useMemo(
        () => openFailure(workloads, rows, clock.engine), [workloads, rows, clock]);
    const groups = useMemo(
        () => collapse(visible(rows, clock.engine, range.seconds)),
        [rows, clock, range.seconds]);
    if (!workloads.length) return <NoWorkloads />;
    const listed = new Set(workloads.map(workload => workload.name));
    const alone = aloneAmong(workloads);
    const count = data.agents.filter(agent => agent.alive).length;
    return (
        <div className={styles.columns}>
            <main>
                <OverviewHeadline count={count} workloads={workloads} failure={failure}
                    now={now} groups={groups} read={read} />
                <div className={styles.range}>
                    <Choice label="Time range" options={RANGES} value={range.value}
                        onChange={choose} />
                </div>
                <Timeline groups={groups} workloads={workloads} clock={clock}
                    range={range.seconds} live={live} onRead={run => setRead(run?.id ?? null)}
                    link={(name, className) => (listed.has(name) ? (
                        <TimelineName name={name} className={className} alone={alone(name)}
                            pressed={pressed === name} onPress={setPressed} />
                    ) : null)} />
                {since !== null && (
                    <p className={styles.since}>History starts at {time(since, now)}</p>
                )}
                <LatestEvents events={data.events} now={now} />
            </main>
            <Workloads workloads={workloads} runs={runs} failing={failure?.name} now={now}
                slots={data.slots} pressed={pressed} />
        </div>
    );
}

export function Overview() {
    const { data, error } = useEngine();
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator is another page: nothing of the old one is drawn again.
    return <Loaded key={data.instance} data={data} live={!error} />;
}
