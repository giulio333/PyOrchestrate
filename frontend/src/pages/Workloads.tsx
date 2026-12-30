// The right column of the Overview.
import { type FocusEvent, useLayoutEffect, useRef } from 'react';
import type { Workload } from '../api/types';
import type { Run } from '../timeline/runs';
import { JobMark } from '../ui/JobMark';
import { ReplicaRing } from '../ui/ReplicaRing';
import { Slots } from '../ui/Slots';
import { Summary } from '../ui/Summary';
import { WorkloadRow } from '../ui/WorkloadRow';
import type { Failure } from './headline';
import { deploymentRow, jobRow, orderJobs } from './lines';
import { aloneAmong, useMorph } from './morph';
import styles from './Overview.module.css';
import { useKeptRange } from './runsOfEngine';
import { workloadHref } from './search';

interface WorkloadsProps {
    workloads: Workload[];
    runs: Run[];
    /** Those that are open. */
    failures: Failure[];
    now: number;
    slots: { used: number; total: number };
    /** The workload whose name over the lines was pressed: its row does not move. */
    pressed: string | null;
    /** By workload_id, when a Job was seen to end. */
    endedSeen: Record<string, number>;
}

interface RowProps {
    workload: Workload;
    /** No other workload has this name in another case. */
    alone: boolean;
    /** Something else turns into the title of its page: here nothing moves. */
    pressed: boolean;
    /** In place of the one it usually has. */
    chip?: string;
}

export function Deployment(
    { workload, alone, pressed, chip, failure }: RowProps & { failure?: Failure },
) {
    const { desired, ready, ...words } = deploymentRow(workload, failure);
    const href = useKeptRange()(workloadHref(workload.name));
    const morph = useMorph(href, alone) && !pressed;
    return (
        <WorkloadRow name={workload.name} href={href} morph={morph} {...words}
            chip={chip ?? words.chip} mark={<ReplicaRing desired={desired} ready={ready} />} />
    );
}

export function Job(
    { workload, alone, pressed, chip, runs, now }: RowProps & { runs: Run[]; now: number },
) {
    const { mark, progress, ...words } = jobRow(workload, runs, now);
    const href = useKeptRange()(workloadHref(workload.name));
    const morph = useMorph(href, alone) && !pressed;
    return (
        <WorkloadRow name={workload.name} href={href} morph={morph} {...words}
            state={progress === undefined ? words.state : `${progress}%`}
            chip={chip ?? words.chip} mark={<JobMark state={mark} progress={progress} />} />
    );
}

/**
 * A row that is folded, or unfolded, is another element, and the focus would fall
 * off the page with the old one: it goes to the new one, opening what hides it.
 */
function useFocusKept(names: string[]) {
    const section = useRef<HTMLElement>(null);
    const focused = useRef<string | null>(null);
    const rows = () => [...section.current!.querySelectorAll('a')];
    useLayoutEffect(() => {
        const at = names.indexOf(focused.current!);
        // Gone for good: another of that name must not be given the focus.
        if (at < 0) focused.current = null;
        const { activeElement, body } = document;
        if (at < 0 || (activeElement && activeElement !== body)) return;
        const row = rows()[at]!;
        const fold = row.closest('details');
        if (fold) fold.open = true;
        row.focus({ preventScroll: true });
    });
    return {
        ref: section,
        onFocus: ({ target }: FocusEvent) => {
            focused.current = names[rows().indexOf(target as HTMLAnchorElement)] ?? null;
        },
        // Not called for a row that React takes away, and a window that is left
        // keeps the focus where it was.
        onBlur: ({ target }: FocusEvent) => {
            if (document.activeElement !== target) focused.current = null;
        },
    };
}

function Jobs({ jobs, alone, pressed, runs, seen, now }: {
    jobs: Workload[];
    seen: Record<string, number>;
    alone: (name: string) => boolean;
    pressed: string | null;
    runs: Run[];
    now: number;
}) {
    const { shown, older } = orderJobs(jobs, runs, seen, now);
    const kept = useFocusKept([...shown, ...older].map(item => item.name));
    const row = (item: Workload) => (
        <Job key={item.name} workload={item} alone={alone(item.name)}
            pressed={pressed === item.name} runs={runs} now={now} />
    );
    return (
        <section {...kept}>
            <h2 className={styles.heading}>Jobs</h2>
            <div className={styles.rows}>{shown.map(row)}</div>
            {older.length > 0 && (
                <details className={styles.older}>
                    <Summary>{older.length} older {older.length === 1 ? 'job' : 'jobs'}</Summary>
                    <div className={styles.rows}>{older.map(row)}</div>
                </details>
            )}
        </section>
    );
}

export function Workloads(props: WorkloadsProps) {
    const { workloads, runs, failures, now, slots, pressed, endedSeen } = props;
    const deployments = workloads.filter(item => item.workload_type === 'deployment');
    const jobs = workloads.filter(item => item.workload_type === 'job');
    const alone = aloneAmong(workloads);
    return (
        <aside className={styles.aside}>
            {deployments.length > 0 && (
                <section>
                    <h2 className={styles.heading}>Deployments</h2>
                    <div className={styles.rows}>
                        {deployments.map(item => (
                            <Deployment key={item.name} workload={item}
                                alone={alone(item.name)} pressed={pressed === item.name}
                                failure={failures.find(({ name }) => name === item.name)} />
                        ))}
                    </div>
                </section>
            )}
            {jobs.length > 0 && (
                <Jobs jobs={jobs} alone={alone} pressed={pressed} runs={runs}
                    seen={endedSeen} now={now} />
            )}
            <section>
                <h2 className={styles.heading}>Worker slots</h2>
                <div className={styles.slots}><Slots {...slots} /></div>
            </section>
        </aside>
    );
}
