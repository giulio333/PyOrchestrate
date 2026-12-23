// What the headline of a page tells of the run under the pointer or the focus.
import type { Workload } from '../api/types';
import { runName } from '../timeline/runName';
import { type Group, runKind } from '../timeline/runs';

/** The run of that id as it is now, null if it is no longer drawn. */
export function readRun(groups: Group[], workloads: Workload[], id: string | null, now: number) {
    for (const group of groups) {
        const run = group.rows.flatMap(row => row.runs).find(item => item.id === id);
        if (!run) continue;
        const words = runName(run, '', group.isJob, now).slice(2);
        const workload = workloads.find(item => item.name === group.name);
        const runs = run.to === null && runKind(run, workload) === 'current';
        const tone = run.outcome === 'failed' ? 'bad' as const
            : runs ? 'good' as const : undefined;
        const note = words[0]!.toUpperCase() + words.slice(1);
        return { group: group.name, agent: run.agent, note, tone };
    }
    return null;
}
