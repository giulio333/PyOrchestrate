// What can be changed of a workload, or why nothing can.
import { useConsoleInfo } from '../api/queries';
import type { EngineState } from '../api/state';
import type { ConsoleInfo, Workload } from '../api/types';
import { CancelJob } from './CancelJob';
import pages from './Overview.module.css';
import { isOpen, neverRan } from './jobs';
import { RunJob } from './RunJob';
import { Scale } from './Scale';
import styles from './Workload.module.css';

const NO_SCALE =
    'The orchestrator does not allow scaling: add scale_workload to its command permissions.';
const NO_CANCEL =
    'The orchestrator does not allow cancelling: add cancel_job to its command permissions.';
const NO_RUN =
    'The orchestrator does not allow running a job: add run_job to its command permissions.';

/** The one change a workload has, whether it is allowed, and what to say if not. */
function changeOf(workload: Workload, info: ConsoleInfo) {
    if (workload.workload_type !== 'job') {
        return { label: 'Scale', allowed: info.can_scale, no: NO_SCALE };
    }
    if (isOpen(workload)) return { label: 'Cancel', allowed: info.can_cancel, no: NO_CANCEL };
    const label = neverRan(workload) ? 'Run' : 'Run again';
    return { label, allowed: info.can_run, no: NO_RUN };
}

export function Controls({ workload, data, live }: {
    workload: Workload; data: EngineState; live: boolean;
}) {
    const info = useConsoleInfo().data;
    // Nothing is offered, nor refused, before the server has said what it allows.
    if (!info) return null;
    const { label, allowed, no } = changeOf(workload, info);
    return (
        <section aria-label={label}>
            {label !== 'Cancel' && <h2 className={pages.heading}>{label}</h2>}
            {!allowed && <p className={styles.why}>{info.read_only ?? no}</p>}
            {allowed && label === 'Cancel' && <CancelJob name={workload.name} live={live} />}
            {allowed && label.startsWith('Run') && (
                <RunJob name={workload.name} label={label} live={live} />
            )}
            {allowed && label === 'Scale' && <Scale workload={workload} data={data} live={live} />}
        </section>
    );
}
