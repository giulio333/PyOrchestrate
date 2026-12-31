// A workload in a list, with what it is doing: the ones of an agent class.
import type { Workload } from '../api/types';
import type { Run } from '../timeline/runs';
import { JobMark } from '../ui/JobMark';
import { ReplicaRing } from '../ui/ReplicaRing';
import { WorkloadRow } from '../ui/WorkloadRow';
import type { Failure } from './headline';
import { deploymentRow, jobRow } from './lines';
import { useKeptRange } from './runsOfEngine';
import { workloadHref } from './search';

interface RowProps {
    workload: Workload;
    /** In place of the one it usually has. */
    chip?: string;
}

/** `failure` is the one of the workload that is open. */
export function Deployment({ workload, chip, failure }: RowProps & { failure?: Failure }) {
    const { desired, ready, ...words } = deploymentRow(workload, failure);
    const href = useKeptRange()(workloadHref(workload.name));
    return (
        <WorkloadRow name={workload.name} href={href} {...words} chip={chip ?? words.chip}
            mark={<ReplicaRing desired={desired} ready={ready} />} />
    );
}

export function Job({ workload, chip, runs, now }: RowProps & { runs: Run[]; now: number }) {
    const { mark, progress, ...words } = jobRow(workload, runs, now);
    const href = useKeptRange()(workloadHref(workload.name));
    return (
        <WorkloadRow name={workload.name} href={href} {...words}
            state={progress === undefined ? words.state : `${progress}%`}
            chip={chip ?? words.chip} mark={<JobMark state={mark} progress={progress} />} />
    );
}
