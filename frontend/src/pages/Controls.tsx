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

/** A Job that has ended is not started from here. */
function RunAgain() {
    return (
        <section aria-label="Run again">
            <h2 className={pages.heading}>Run again</h2>
            <p className={styles.why}>
                A job runs once. To run it again, apply it from your program with a new name.
            </p>
        </section>
    );
}

export function Controls({ workload, data, live }: {
    workload: Workload; data: EngineState; live: boolean;
}) {
    const info = useConsoleInfo().data;
    const isJob = workload.workload_type === 'job';
    // The orchestrator has no command for it, whatever it allows.
    if (isJob && workload.result !== null) return <RunAgain />;
    // Nothing is offered, nor refused, before the server has said what it allows.
    if (!info) return null;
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
