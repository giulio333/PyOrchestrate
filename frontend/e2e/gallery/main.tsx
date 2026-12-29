// Every component in all its states, for the browser tests and for the eye.
// Served by the development server of Vite only; never part of the build.
import { type ReactNode, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';
import type { EngineState } from '../../src/api/state';
import { Scale } from '../../src/pages/Scale';
import { job, workload } from '../../src/timeline/fake';
import { Timeline } from '../../src/timeline/Timeline';
import { Button } from '../../src/ui/Button';
import { ChangeRow } from '../../src/ui/ChangeRow';
import { Check } from '../../src/ui/Check';
import { Chip } from '../../src/ui/Chip';
import { Choice } from '../../src/ui/Choice';
import { Digits } from '../../src/ui/Digits';
import { EventList } from '../../src/ui/EventList';
import { Explained } from '../../src/ui/Explained';
import { Fact } from '../../src/ui/Fact';
import { Field } from '../../src/ui/Field';
import { Header } from '../../src/ui/Header';
import { Headline } from '../../src/ui/Headline';
import { JobMark } from '../../src/ui/JobMark';
import { ReadingProvider } from '../../src/ui/motion';
import { Notice } from '../../src/ui/Notice';
import { ReplicaRing } from '../../src/ui/ReplicaRing';
import { Select } from '../../src/ui/Select';
import { Slots } from '../../src/ui/Slots';
import { Stepper } from '../../src/ui/Stepper';
import { WorkloadRow } from '../../src/ui/WorkloadRow';
import { NOW } from './scene';
import { TimelineScene } from './TimelineScene';
import '../../src/styles/tokens.css';
import '../../src/styles/base.css';

const LONG = 'a-very-long-name-that-nobody-should-have-chosen-but-somebody-will-'.repeat(3);

function Shown({ name, children }: { name: string; children: ReactNode }) {
    return (
        <section data-testid={`component-${name}`} style={{ marginBottom: 'var(--space-14)' }}>
            {children}
        </section>
    );
}

function Headers() {
    return (
        <Shown name="Header">
            <Header current="Overview" address="127.0.0.1:5555" />
            <Header current="History" address="127.0.0.1:5555" lost />
            <Header current="Manifest" address={`${LONG}:5555`} />
            <Header current="Overview" />
            <Header current="Manifest" address="127.0.0.1:5555" doing="Applying" />
        </Shown>
    );
}

function Headlines() {
    return (
        <>
            <Shown name="Headline">
                <Headline title="Overview" note="cleanup failed at 14:09" tone="bad">
                    <Digits value={8} /> agents running
                </Headline>
                <Headline title="Overview" note="All workloads are fine" tone="good">
                    1 agent running
                </Headline>
                <Headline title={LONG} note="collector is starting 2 replicas">{LONG}</Headline>
            </Shown>
            <Shown name="Notice">
                <Notice title="Not answering">The data below is from 14:09.</Notice>
                <p />
                <Notice tone="bad">{LONG}</Notice>
            </Shown>
        </>
    );
}

function Rows() {
    return (
        <>
            <Shown name="WorkloadRow">
                <div style={{ display: 'grid', gap: 26, maxWidth: 'var(--width-aside)' }}>
                    <WorkloadRow name="collector" href="/workloads/collector" chip="×3"
                        detail="Revision 5" state="Ready" tone="good"
                        mark={<ReplicaRing desired={3} ready={3} />} />
                    <WorkloadRow name="notifier" chip="×3" detail="2 waiting for a slot"
                        state="1 of 3" tone="moving" mark={<ReplicaRing desired={3} ready={1} />} />
                    <WorkloadRow name="cleanup" chip="14:09" detail={LONG} state="Failed"
                        tone="bad" mark={<JobMark state="failed" />} />
                    <WorkloadRow name={LONG} state="Done" mark={<JobMark state="done" />} />
                </div>
            </Shown>
            <Shown name="ReplicaRing">
                {[[0, 0], [1, 0], [1, 1], [3, 2], [8, 5], [20, 13]].map(([desired, ready]) => (
                    <ReplicaRing key={`${desired}-${ready}`} desired={desired!} ready={ready!} />
                ))}
            </Shown>
            <Shown name="JobMark">
                <JobMark state="done" /> <JobMark state="running" /> <JobMark state="failed" />
            </Shown>
            <Shown name="Chip"><Chip>×3</Chip> <Chip>14:09</Chip> <Chip>{LONG}</Chip></Shown>
            <Shown name="Explained"><Explained meaning="Messages waiting">pending</Explained></Shown>
        </>
    );
}

function Counts() {
    const [count, setCount] = useState(12);
    return (
        <>
            <Shown name="Digits">
                <span data-testid="count"><Digits value={count} /></span>{' '}
                <button type="button" onClick={() => setCount(value => value - 3)}>Count down</button>
            </Shown>
            <Shown name="Slots">
                <Slots used={8} total={12} />
                <p />
                <Slots used={21} total={64} />
            </Shown>
            <Shown name="Stepper">
                <div style={{ maxWidth: 'var(--width-aside)' }}>
                    <Stepper label="Replicas" value={count} onChange={setCount} min={0} max={12}
                        unit="replicas" />
                </div>
            </Shown>
        </>
    );
}

const EVENTS = [
    { seq: 1, time: '22 Dec 14:08', text: 'collector started a replica' },
    { seq: 2, time: '14:09', text: `cleanup failed, RuntimeError: ${LONG}` },
    { seq: 3, time: '14:10', text: 'cleanup started' },
];

function Events() {
    const [events, setEvents] = useState(EVENTS);
    const more = () => setEvents(old => [
        ...old, { seq: old.length + 1, time: '14:11', text: `event ${old.length + 1}` },
    ]);
    return (
        <Shown name="EventList">
            <EventList events={events} />
            <EventList events={[]} visible={1} />
            <button type="button" onClick={more}>Add an event</button>
        </Shown>
    );
}

function Controls() {
    const [value, setValue] = useState('form');
    const [text, setText] = useState('10.0');
    return (
        <>
            <Shown name="Choice">
                <Choice label="View" value={value} onChange={setValue}
                    options={[{ value: 'form', label: 'Form' }, { value: 'yaml', label: 'YAML' }]} />
            </Shown>
            <Shown name="Button">
                <Button kind="main">Scale to 5</Button> <Button>Cancel job</Button>{' '}
                <Button kind="plain">Give up</Button> <Button disabled>Apply 2 changes</Button>
                <p />
                <Button kind="main" wide>Apply 2 changes</Button>
            </Shown>
            <Shown name="Field">
                <Field label="interval" value={text} onChange={setText} hint="was 5.0" />
                <p />
                <Field label="Replicas" value="-1" error="Must be a whole number, 0 or more" />
                <p />
                <Field label={LONG} value="" placeholder="floor-1" disabled />
                <p />
                <Field label="port" value="0" hint="default" error="1 to 65535" />
                <p />
                <Field label="note" value={'first line\nsecond line'} multiline onChange={() => {}}
                    hint="Was empty" />
            </Shown>
            <Choices />
            <Shown name="ChangeRow">
                <ChangeRow name="collector" field="interval" before="5.0" after="10.0"
                    effect="3 replicas restart, one at a time" />
                <p />
                <ChangeRow name={LONG} onName={() => {}} after={LONG} />
                <p />
                <ChangeRow name="collector" effect="Replaces 3 replicas, config changed" fields={[
                    { field: 'interval', before: '5.0', after: '10.0' },
                    { field: 'source', before: 'site.source', after: LONG },
                ]} />
                <p />
                <ChangeRow name="Route /status" removed after="Removed" />
            </Shown>
        </>
    );
}

/** What a Field cannot hold: one of several, on or off, and what is not to be changed. */
function Choices() {
    const [agent, setAgent] = useState('Collector');
    const [on, setOn] = useState(true);
    const agents = ['Collector', 'Publisher', LONG].map(name => ({ value: name, label: name }));
    const more = <button type="button" onClick={() => setAgent('Gone')}>Use another agent</button>;
    return (
        <>
            <Shown name="Select">
                <Select label="Agent" name="collector agent" value={agent} options={agents}
                    onChange={setAgent} hint="Was Publisher" />
                {more}
                <p />
                <Select label={LONG} value={LONG} options={agents} onChange={() => {}} disabled
                    error="No agent of this name" />
            </Shown>
            <Shown name="Check">
                <Check checked={on} onChange={setOn}>Remove 2 resources</Check>{' '}
                <Check checked={false} onChange={() => {}} disabled>status</Check>{' '}
                <Check checked={false} onChange={() => {}}>{LONG}</Check>{' '}
                <Check checked onChange={() => {}} error="No agent has it">reset</Check>
            </Shown>
            <Shown name="Fact">
                <Fact label="folder" hint="Set in code">&quot;/data&quot;</Fact>
                <p />
                <Fact label={LONG} hint="Read only">{LONG}</Fact>
            </Shown>
        </>
    );
}

const client = new QueryClient();

/** The control of a Deployment, which what allows it can take away. */
function Scaling() {
    const [allowed, setAllowed] = useState(true);
    const own = workload('collector', { desired_replicas: 3 });
    const data = {
        workloads: [own], slots: { used: 3, total: 8 }, clock: { engine: NOW, local: 0 },
    } as unknown as EngineState;
    return (
        <Shown name="Scale">
            <button type="button" onClick={() => setAllowed(false)}>Stop allowing scaling</button>
            <QueryClientProvider client={client}>
                {allowed && <Scale workload={own} data={data} live />}
            </QueryClientProvider>
        </Shown>
    );
}

const clock = { engine: NOW, local: performance.now() };
const quiet = { live: false, clock, range: 900, onRead: () => {} };

/** A run of two seconds, one with a long name, rows left out and replicas in the queue. */
function Extremes() {
    const names = [LONG, 'queued'];
    const listed = [job(names[0]!), workload(names[1]!)];
    const run = {
        id: 'x#1', agent: 'x', workload: LONG, workloadId: null, isJob: true, revision: null,
        from: NOW - 302, to: NOW - 300, outcome: 'failed' as const, reason: LONG,
    };
    return (
        <Shown name="TimelineExtremes">
            <Timeline {...quiet} workloads={listed} groups={[
                { name: LONG, isJob: true, waiting: 0, folded: 88, rows: [{ place: 0, runs: [run] }] },
                { name: 'queued', isJob: false, waiting: 2, folded: 0, rows: [] },
            ]} />
            <Timeline {...quiet} workloads={[]} groups={[]} />
        </Shown>
    );
}

/** Rows left out and replicas in the queue, coming and going above another row. */
function Folding() {
    const [reading, setReading] = useState(0);
    const some = reading % 2 === 1;
    const row = (name: string) => ({
        place: 0,
        runs: [{
            id: `${name}#1`, agent: name, workload: name, workloadId: null, isJob: false,
            revision: 1, from: NOW - 300, to: null, outcome: null, reason: null,
        }],
    });
    return (
        <Shown name="Folding">
            <button type="button" onClick={() => setReading(old => old + 1)}>Fold rows</button>
            <ReadingProvider value={reading}>
                <Timeline {...quiet} workloads={[]} groups={[
                    {
                        name: 'many', isJob: false, waiting: some ? 2 : 0,
                        folded: some ? 3 : 0, rows: [row('many')],
                    },
                    { name: 'below', isJob: false, waiting: 0, folded: 0, rows: [row('below')] },
                ]} />
            </ReadingProvider>
        </Shown>
    );
}

createRoot(document.getElementById('root')!).render(
    <MemoryRouter>
        <Shown name="Timeline"><TimelineScene /></Shown>
        {!location.search && (
            // The rest of the page has been read, once.
            <ReadingProvider value={1}>
                <Headers />
                <Headlines />
                <Rows />
                <Counts />
                <Events />
                <Controls />
                <Extremes />
                <Folding />
                <Scaling />
            </ReadingProvider>
        )}
    </MemoryRouter>,
);
