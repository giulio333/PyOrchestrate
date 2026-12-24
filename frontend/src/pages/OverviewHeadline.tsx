// The heading of the Overview: how many agents run and what is worth knowing,
// or the run that is being read.
import type { Workload } from '../api/types';
import type { Group } from '../timeline/runs';
import { Digits } from '../ui/Digits';
import { Headline } from '../ui/Headline';
import { type Failure, headline } from './headline';
import { readRun } from './reading';

type Told = {
    count: number; workloads: Workload[]; failure: Failure; groups: Group[];
    read: string | null; now: number;
};

function agents(count: number) {
    if (!count) return 'No agents running';
    return <><Digits value={count} /> {count === 1 ? 'agent' : 'agents'} running</>;
}

export function OverviewHeadline(props: Told | { count: null }) {
    if (props.count === null) {
        return <Headline title="Overview">No workloads yet</Headline>;
    }
    const { note, tone } = headline(props);
    const run = readRun(props.groups, props.workloads, props.read, props.now);
    return (
        <Headline title="Overview" note={note} tone={tone} reading={run && { fact: run.group, note: run.note, tone: run.tone }}>
            {agents(props.count)}
        </Headline>
    );
}
