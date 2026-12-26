// How far a Job is: without a result it may be going on, or have never run.
import type { Workload } from '../api/types';

/** A Job that waits for someone to run it; its `result` alone does not tell. */
export const neverRan = (workload: Workload) => workload.runs_started === 0;

/** A Job with a run that has not ended. */
export const isOpen = (workload: Workload) =>
    workload.workload_type === 'job' && workload.result === null && !neverRan(workload);
