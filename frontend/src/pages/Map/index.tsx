// The Map: what the orchestrator is made of, how it is connected and who calls whom.
import { type ReactNode, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { useClasses, useEngine } from '../../api/queries';
import type { EngineState } from '../../api/state';
import type { Connections } from '../../api/types';
import { Headline } from '../../ui/Headline';
import { useMedia } from '../../ui/motion';
import { arrange } from '../../timeline/runs';
import { useHeadingAfter } from '../focus';
import { openFailures } from '../headline';
import { HowToStart } from '../HowToStart';
import pages from '../Overview.module.css';
import { useKeptRange, useRuns } from '../runsOfEngine';
import { Drawing } from './Drawing';
import { Legend } from './Legend';
import { List } from './List';
import styles from './Map.module.css';
import { mapModel } from './model';
import { counted, mapNote } from './sentences';

/** Where the columns no longer fit side by side. */
const NARROW = '(max-width: 1199.98px)';

/** What the page shows changes with the readings: the focus on its heading stays there. */
function Main({ children }: { children: ReactNode }) {
    const page = useRef<HTMLElement>(null);
    useHeadingAfter(page);
    return <main ref={page}>{children}</main>;
}

function Loaded({ data, connections }: { data: EngineState; connections: Connections }) {
    const runs = useRuns(data);
    const { data: classes } = useClasses(data);
    const narrow = useMedia(NARROW);
    const home = useKeptRange()('/');
    const { workloads, endedSeen, slots } = data;
    // Once per reading, not at every part pointed at.
    const [asked, setAsked] = useState<string[]>([]);
    const model = useMemo(
        () => mapModel({ connections, workloads, runs, endedSeen, now: connections.now, asked }),
        [connections, workloads, runs, endedSeen, asked]);
    const failures = useMemo(
        () => openFailures(workloads, arrange(runs, workloads), data.clock.engine),
        [workloads, runs, data.clock]);
    // The next ones go after these, whatever their names.
    const added = model.rows.flatMap(row => row.services)
        .filter(({ name, registered }) => !registered && !asked.includes(name));
    if (added.length) setAsked([...asked, ...added.map(({ name }) => name)]);
    const told = { model, connections, workloads, runs, failures, now: data.clock.engine };
    const older = model.olderJobs > 0 && (
        <Link to={home}>{model.olderJobs} more {model.olderJobs === 1 ? 'job' : 'jobs'}</Link>
    );
    return (
        <Main>
            <Headline title="Map" {...mapNote(model)}>{counted(connections)}</Headline>
            {narrow ? (
                <>
                    <List {...told} />
                    {older && <p className={styles.olderListed}>{older}</p>}
                </>
            ) : (
                <>
                    <Legend model={model} />
                    <Drawing {...told} classes={classes} slots={slots} older={older} />
                </>
            )}
        </Main>
    );
}

function Page({ data }: { data: EngineState }) {
    const { connections, workloads } = data;
    if (!workloads.length) {
        return <Main><Headline title="Map">No workloads yet</Headline><HowToStart /></Main>;
    }
    if (connections === null) {
        return <Main><Headline title="Map">Reading the connections</Headline></Main>;
    }
    if ('refusal' in connections) {
        return (
            <Main>
                <Headline title="Map">The map cannot be shown</Headline>
                <p className={pages.hint}>{connections.refusal}</p>
            </Main>
        );
    }
    return <Loaded data={data} connections={connections.state} />;
}

export function MapPage() {
    const { data } = useEngine({ connections: true });
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator is another page: nothing of the old one is drawn again.
    return <Page key={data.instance} data={data} />;
}
