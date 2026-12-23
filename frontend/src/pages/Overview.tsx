// The first page: what runs, what failed and what is changing.
import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import { buildRuns, arrange, collapse, visible, type Run } from '../timeline/runs';
import { Timeline } from '../timeline/Timeline';
import { Choice } from '../ui/Choice';
import { time } from '../ui/format';
import { openFailure } from './headline';
import { LatestEvents } from './LatestEvents';
import styles from './Overview.module.css';
import { OverviewHeadline } from './OverviewHeadline';
import { Workloads } from './Workloads';

const RANGES = [
    { value: '15m', label: '15 min', seconds: 900 },
    { value: '1h', label: '1 h', seconds: 3600 },
    { value: '6h', label: '6 h', seconds: 21_600 },
    { value: '24h', label: '24 h', seconds: 86_400 },
];

/** The range the address asks for; choosing one does not add to the history. */
function useRange() {
    const [params, setParams] = useSearchParams();
    const range = RANGES.find(item => item.value === params.get('range')) ?? RANGES[0]!;
    const choose = (value: string) => setParams(old => {
        old.set('range', value);
        return old;
    }, { replace: true });
    return { range, choose };
}

/** The runs, built again only when an event or an agent that matters is new. */
function useRuns({ events, agents }: EngineState): Run[] {
    const alive = agents.filter(agent => agent.alive && agent.workload !== null);
    const matters = JSON.stringify(
        alive.map(agent => [agent.agent_name, agent.workload, agent.revision]));
    return useMemo(() => buildRuns(events, alive), [events, matters]);
}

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
                    range={range.seconds} live={live} onRead={run => setRead(run?.id ?? null)} />
                {since !== null && (
                    <p className={styles.since}>History starts at {time(since, now)}</p>
                )}
                <LatestEvents events={data.events} now={now} />
            </main>
            <Workloads workloads={workloads} runs={runs} failing={failure?.name} now={now}
                slots={data.slots} />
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
