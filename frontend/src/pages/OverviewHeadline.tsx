// The heading of the Overview: how many agents run and what is worth knowing,
// or the run that is being read.
import type { Workload } from '../api/types';
import { runName } from '../timeline/runName';
import { type Group, type Run, runKind } from '../timeline/runs';
import { Digits } from '../ui/Digits';
import { Headline, type HeadlineProps } from '../ui/Headline';
import { headline } from './headline';

type Told = {
    count: number; workloads: Workload[]; runs: Run[]; groups: Group[];
    read: string | null; now: number;
};

/** The run of that id as it is now, null if it is no longer drawn. */
function reading({ groups, workloads, read, now }: Told) {
    for (const group of groups) {
        const run = group.rows.flatMap(row => row.runs).find(item => item.id === read);
        if (!run) continue;
        const words = runName(run, '', group.isJob, now).slice(2);
        const workload = workloads.find(item => item.name === group.name);
        const runs = run.to === null && runKind(run, workload) === 'current';
        const tone: HeadlineProps['tone'] = run.outcome === 'failed' ? 'bad'
            : runs ? 'good' : undefined;
        return { name: group.name, note: words[0]!.toUpperCase() + words.slice(1), tone };
    }
    return null;
}

function agents(count: number) {
    if (!count) return 'No agents running';
    return <><Digits value={count} /> {count === 1 ? 'agent' : 'agents'} running</>;
}

export function OverviewHeadline(props: Told | { count: null }) {
    if (props.count === null) {
        return <Headline title="Overview">No workloads yet</Headline>;
    }
    const run = reading(props);
    const { note, tone } = run ?? headline(props);
    return (
        <Headline title="Overview" note={note} tone={tone} reading={Boolean(run)}>
            {run ? run.name : agents(props.count)}
        </Headline>
    );
}
