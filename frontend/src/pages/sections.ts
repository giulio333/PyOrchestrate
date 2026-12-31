// How the Overview orders the workloads, and what it writes beside each name.
import type { Workload } from '../api/types';
import type { Group, Run } from '../timeline/runs';
import type { Failure } from './headline';
import { deploymentRow, type JobLine, jobRow, orderJobs } from './lines';

/** Of one workload: its sign, its name, what is under it and, at the end, its state. */
export interface Line {
    mark: { desired: number; ready: number } | JobLine['mark'];
    progress?: number;
    chip?: string;
    detail: string;
    state: string;
    tone: 'good' | 'bad' | 'moving' | 'plain';
}

export function lineOf(workload: Workload, runs: Run[], now: number, failure?: Failure): Line {
    if (workload.workload_type === 'job') {
        const { mark, progress, chip, detail, state, tone } = jobRow(workload, runs, now);
        return {
            mark, progress, detail: [chip, detail].filter(Boolean).join(', '), tone,
            state: progress === undefined ? state : `${progress}%`,
        };
    }
    const { desired, ready, chip, detail, state, tone } = deploymentRow(workload, failure);
    // The first revision is no news.
    return { mark: { desired, ready }, chip, detail: detail === 'Revision 1' ? '' : detail, state, tone };
}

/** The workloads by section, each in one of them alone. */
export function sectionsOf(
    workloads: Workload[], { failures, runs, seen, now }: {
        failures: Map<string, Failure>; runs: Run[]; seen: Record<string, number>; now: number;
    },
) {
    // Not one that recovered: its failure is open, and yet it is ready.
    const bad = (item: Workload) => failures.has(item.name)
        && lineOf(item, runs, now, failures.get(item.name)).tone === 'bad';
    const isJob = (item: Workload) => item.workload_type === 'job';
    const troubled = workloads.filter(bad);
    const fine = workloads.filter(item => !bad(item));
    const jobs = fine.filter(isJob);
    return {
        attention: [...troubled.filter(item => !isJob(item)), ...troubled.filter(isJob)],
        deployments: fine.filter(item => !isJob(item)),
        jobs: { count: jobs.length, ...orderJobs(jobs, runs, seen, now) },
    };
}

/** From one line of a workload to the next, in pixels: many are closer together. */
export function pitchOf({ rows }: Pick<Group, 'rows'>): number {
    const failed = rows.some(row => row.runs.some(run => run.outcome === 'failed'));
    // The crosses of two lines must not touch, unless that would take half the page.
    if (failed) return rows.length <= 3 ? 13 : 8;
    return rows.length <= 4 ? 6 : rows.length <= 8 ? 4 : 3;
}
