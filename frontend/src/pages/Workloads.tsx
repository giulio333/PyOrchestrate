// The right column of the Overview.
import { useViewTransitionState } from 'react-router';
import type { Workload } from '../api/types';
import type { Run } from '../timeline/runs';
import { JobMark } from '../ui/JobMark';
import { ReplicaRing } from '../ui/ReplicaRing';
import { Slots } from '../ui/Slots';
import { WorkloadRow } from '../ui/WorkloadRow';
import { deploymentRow, jobRow } from './lines';
import styles from './Overview.module.css';
import { workloadHref } from './search';

interface WorkloadsProps {
    workloads: Workload[];
    runs: Run[];
    /** The workload with the failure that is open. */
    failing?: string;
    now: number;
    slots: { used: number; total: number };
}

/**
 * Whether the name of this row is the one that moves. The router matches an
 * address whatever its case, and two elements with one name stop the movement:
 * of names that differ only in case, none moves.
 */
function useMorph(href: string, alone: boolean): boolean {
    return useViewTransitionState(href) && alone;
}

interface RowProps {
    workload: Workload;
    /** No other workload has this name in another case. */
    alone: boolean;
}

function Deployment({ workload, alone, failing }: RowProps & { failing: boolean }) {
    const { desired, ready, ...words } = deploymentRow(workload, failing);
    const href = workloadHref(workload.name);
    const morph = useMorph(href, alone);
    return (
        <WorkloadRow name={workload.name} href={href} morph={morph} {...words}
            mark={<ReplicaRing desired={desired} ready={ready} />} />
    );
}

function Job({ workload, alone, runs, now }: RowProps & { runs: Run[]; now: number }) {
    const { mark, ...words } = jobRow(workload, runs, now);
    const href = workloadHref(workload.name);
    const morph = useMorph(href, alone);
    return (
        <WorkloadRow name={workload.name} href={href} morph={morph} {...words}
            mark={<JobMark state={mark} />} />
    );
}

export function Workloads({ workloads, runs, failing, now, slots }: WorkloadsProps) {
    const deployments = workloads.filter(item => item.workload_type === 'deployment');
    const jobs = workloads.filter(item => item.workload_type === 'job');
    const names = workloads.map(item => item.name.toLowerCase());
    const alone = ({ name }: Workload) =>
        names.indexOf(name.toLowerCase()) === names.lastIndexOf(name.toLowerCase());
    return (
        <aside className={styles.aside}>
            {deployments.length > 0 && (
                <section>
                    <h2 className={styles.heading}>Deployments</h2>
                    <div className={styles.rows}>
                        {deployments.map(item => (
                            <Deployment key={item.name} workload={item} alone={alone(item)}
                                failing={failing === item.name} />
                        ))}
                    </div>
                </section>
            )}
            {jobs.length > 0 && (
                <section>
                    <h2 className={styles.heading}>Jobs</h2>
                    <div className={styles.rows}>
                        {jobs.map(item => (
                            <Job key={item.name} workload={item} alone={alone(item)}
                                runs={runs} now={now} />
                        ))}
                    </div>
                </section>
            )}
            <section>
                <h2 className={styles.heading}>Worker slots</h2>
                <div className={styles.slots}><Slots {...slots} /></div>
            </section>
        </aside>
    );
}
