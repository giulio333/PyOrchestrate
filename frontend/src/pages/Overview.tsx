// The first page: what runs, what failed and what is changing.
import { useMemo, useState } from 'react';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import { arrange, collapse, slotWaiters, visible } from '../timeline/runs';
import { Choice } from '../ui/Choice';
import { Board } from './Board';
import { openFailures } from './headline';
import { rememberRows } from './happened';
import { HowToStart } from './HowToStart';
import styles from './Overview.module.css';
import { OverviewHeadline } from './OverviewHeadline';
import { Pulse } from './Pulse';
import { RANGES, useRange, useRuns } from './runsOfEngine';
import { momentOf, partAt, slicesOf } from './slices';

function NoWorkloads() {
    return (
        <main>
            <OverviewHeadline count={null} />
            <HowToStart />
        </main>
    );
}

function Loaded({ data, live }: { data: EngineState; live: boolean }) {
    const { range, choose } = useRange();
    const [read, setRead] = useState<string | null>(null);
    /** The end of the part of the range that is read. */
    const [part, setPart] = useState<number | null>(null);
    const [rowsOf] = useState(rememberRows);
    const runs = useRuns(data);
    const { workloads, clock, since } = data;
    const now = clock.engine;
    // Once per reading, not at every hover.
    const rows = useMemo(() => arrange(runs, workloads), [runs, workloads]);
    const failures = useMemo(
        () => openFailures(workloads, rows, clock.engine), [workloads, rows, clock]);
    const groups = useMemo(
        () => collapse(visible(rows, clock.engine, range.seconds)),
        [rows, clock, range.seconds]);
    const slices = useMemo(
        () => slicesOf(runs, rowsOf(data.events), { now: clock.engine, range: range.seconds, since }),
        [runs, data.events, clock, range.seconds, since, rowsOf]);
    if (!workloads.length) return <NoWorkloads />;
    const count = data.agents.filter(agent => agent.alive).length;
    const at = partAt(slices, part);
    const waiting = workloads.reduce((sum, item) => sum + slotWaiters(item), 0);
    return (
        <main>
            <div className={styles.top}>
                <OverviewHeadline count={count} workloads={workloads} failures={failures}
                    now={now} groups={groups} read={read}
                    moment={at < 0 ? null : momentOf(slices[at]!, now)} />
                <Pulse slices={slices} slots={data.slots} waiting={waiting} now={now}
                    at={at} onRead={setPart} />
            </div>
            <Board groups={groups} workloads={workloads} runs={runs} failures={failures}
                seen={data.endedSeen} clock={clock} since={since} range={range.seconds}
                live={live} onRead={run => setRead(run?.id ?? null)}
                choice={<Choice label="Time range" options={RANGES} value={range.value}
                    onChange={choose} />} />
        </main>
    );
}

export function Overview() {
    const { data, error } = useEngine();
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator is another page: nothing of the old one is drawn again.
    return <Loaded key={data.instance} data={data} live={!error} />;
}
