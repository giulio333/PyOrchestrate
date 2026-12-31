// The heading of the Overview: how many agents run and what is worth knowing,
// or the run or the moment that is being read.
import { Fragment } from 'react';
import { Link } from 'react-router';
import type { Workload } from '../api/types';
import type { Group } from '../timeline/runs';
import { Digits } from '../ui/Digits';
import { Headline } from '../ui/Headline';
import { useReducedMotion } from '../ui/motion';
import { attention, type Failure, headline } from './headline';
import styles from './Overview.module.css';
import { readRun } from './reading';
import { useKeptRange } from './runsOfEngine';
import type { momentOf } from './slices';
import { workloadHref } from './search';

type Told = {
    count: number; workloads: Workload[]; failures: Failure[]; groups: Group[];
    read: string | null; now: number;
    /** What is read on the drawing beside it. */
    moment: ReturnType<typeof momentOf> | null;
};

function agents(count: number) {
    if (!count) return 'No agents running';
    return <><Digits value={count} /> {count === 1 ? 'agent' : 'agents'} running</>;
}

/** The workloads that failed, each a link to its page. */
function Attention({ failures, now }: { failures: Failure[]; now: number }) {
    const reduced = useReducedMotion();
    const kept = useKeptRange();
    const { before, names, after } = attention(failures, now)!;
    return (
        <>
            {before}
            {names.map((name, i) => (
                <Fragment key={name}>
                    {i > 0 && ', '}
                    <Link to={kept(workloadHref(name))} viewTransition={!reduced}
                        className={styles.failed}>{name}</Link>
                </Fragment>
            ))}
            {after}
        </>
    );
}

export function OverviewHeadline(props: Told | { count: null }) {
    if (props.count === null) {
        return <Headline title="Overview">No workloads yet</Headline>;
    }
    const { note, tone } = headline(props);
    const run = readRun(props.groups, props.workloads, props.read, props.now);
    const told = props.failures.length > 0
        ? <Attention failures={props.failures} now={props.now} /> : note;
    return (
        <Headline title="Overview" note={told} tone={tone} 
            reading={props.moment ?? (run && { fact: run.group, note: run.note, tone: run.tone })}>
            {agents(props.count)}
        </Headline>
    );
}
