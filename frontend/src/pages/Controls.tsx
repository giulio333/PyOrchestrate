// What can be changed of a workload, or why nothing can.
import { useConsoleInfo } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { CancelJob } from './CancelJob';
import pages from './Overview.module.css';
import { Scale } from './Scale';
import styles from './Workload.module.css';

const NO_SCALE =
    'The orchestrator does not allow scaling: add scale_workload to its command permissions.';
const NO_CANCEL =
    'The orchestrator does not allow cancelling: add cancel_job to its command permissions.';

export function Controls({ workload, data, live }: {
    workload: Workload; data: EngineState; live: boolean;
}) {
    const info = useConsoleInfo().data;
    const isJob = workload.workload_type === 'job';
    // Nothing is offered, nor refused, before the server has said what it allows.
    if (!info || (isJob && workload.result !== null)) return null;
    const why = info.read_only ?? (isJob ? NO_CANCEL : NO_SCALE);
    const allowed = isJob ? info.can_cancel : info.can_scale;
    return (
        <section aria-label={isJob ? 'Cancel' : 'Scale'}>
            {!isJob && <h2 className={pages.heading}>Scale</h2>}
            {!allowed && <p className={styles.why}>{why}</p>}
            {allowed && isJob && <CancelJob name={workload.name} live={live} />}
            {allowed && !isJob && <Scale workload={workload} data={data} live={live} />}
        </section>
    );
}
