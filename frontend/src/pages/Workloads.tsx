// The right column of the Overview.
import type { Workload } from '../api/types';
import type { Run } from '../timeline/runs';
import { JobMark } from '../ui/JobMark';
import { ReplicaRing } from '../ui/ReplicaRing';
import { Slots } from '../ui/Slots';
import { WorkloadRow } from '../ui/WorkloadRow';
import { openFailure } from './headline';
import { deploymentRow, jobRow } from './lines';
import styles from './Overview.module.css';
import { workloadHref } from './search';

interface WorkloadsProps {
    workloads: Workload[];
    runs: Run[];
    now: number;
    slots: { used: number; total: number };
}

function Deployment({ workload, failing }: { workload: Workload; failing: boolean }) {
    const { desired, ready, ...words } = deploymentRow(workload, failing);
    return (
        <WorkloadRow name={workload.name} href={workloadHref(workload.name)} {...words}
            mark={<ReplicaRing desired={desired} ready={ready} />} />
    );
}

function Job({ workload, runs, now }: { workload: Workload; runs: Run[]; now: number }) {
    const { mark, ...words } = jobRow(workload, runs, now);
    return (
        <WorkloadRow name={workload.name} href={workloadHref(workload.name)} {...words}
            mark={<JobMark state={mark} />} />
    );
}

export function Workloads({ workloads, runs, now, slots }: WorkloadsProps) {
    const failing = openFailure(workloads, runs, now)?.name;
    const deployments = workloads.filter(item => item.workload_type === 'deployment');
    const jobs = workloads.filter(item => item.workload_type === 'job');
    return (
        <aside className={styles.aside}>
            {deployments.length > 0 && (
                <section>
                    <h2 className={styles.heading}>Deployments</h2>
                    <div className={styles.rows}>
                        {deployments.map(item => (
                            <Deployment key={item.name} workload={item}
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
                            <Job key={item.name} workload={item} runs={runs} now={now} />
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
