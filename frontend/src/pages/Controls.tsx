// What can be changed of a workload, or why nothing can.
import { useConsoleInfo } from '../api/queries';
import type { EngineState } from '../api/state';
import type { ConsoleInfo, Workload } from '../api/types';
import { CancelJob } from './CancelJob';
import pages from './Overview.module.css';
import { RunAgain } from './RunAgain';
import { Scale } from './Scale';
import styles from './Workload.module.css';

const NO_SCALE =
    'The orchestrator does not allow scaling: add scale_workload to its command permissions.';
const NO_CANCEL =
    'The orchestrator does not allow cancelling: add cancel_job to its command permissions.';
const NO_RERUN = 'The orchestrator does not allow running a job again: '
    + 'add rerun_job to its command permissions.';

/** The one change a workload has, whether it is allowed, and what to say if not. */
function changeOf({ workload_type, result }: Workload, info: ConsoleInfo) {
    if (workload_type !== 'job') {
        return { label: 'Scale', allowed: info.can_scale, no: NO_SCALE };
    }
    if (result === null) return { label: 'Cancel', allowed: info.can_cancel, no: NO_CANCEL };
    return { label: 'Run again', allowed: info.can_rerun, no: NO_RERUN };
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
            {allowed && label === 'Run again' && <RunAgain name={workload.name} live={live} />}
            {allowed && label === 'Scale' && <Scale workload={workload} data={data} live={live} />}
        </section>
    );
}
