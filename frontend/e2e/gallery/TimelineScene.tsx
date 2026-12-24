import { Profiler, useRef, useState } from 'react';
import type { HistoryEvent, Workload } from '../../src/api/types';
import type { Run } from '../../src/timeline/runs';
import { Timeline } from '../../src/timeline/Timeline';
import { workload } from '../../src/timeline/fake';
import { Choice } from '../../src/ui/Choice';
import { EventList } from '../../src/ui/EventList';
import { ReadingProvider } from '../../src/ui/motion';
import { add, crowd, drawn, initialEvents, NOW, workloads } from './scene';

const RANGES = [
    { value: '900', label: '15 min' }, { value: '3600', label: '1 h' },
    { value: '21600', label: '6 h' }, { value: '86400', label: '24 h' },
];
const query = new URLSearchParams(location.search);
/** `?late`: nothing has been read when the page is drawn, as before a first reading. */
const late = query.has('late');

/** Readings of an engine whose clock started at NOW when the page did. */
function useScene() {
    const loaded = useRef(performance.now());
    const now = () => NOW + (performance.now() - loaded.current) / 1000;
    const read = () => ({ engine: now(), local: performance.now() });
    const [state, setState] = useState(() => ({
        events: late ? [] : initialEvents, listed: late ? [] : workloads,
        clock: { engine: NOW, local: loaded.current }, arrived: !late,
    }));
    const change = (next: Partial<typeof state> = {}) =>
        setState(old => ({
            ...old,
            ...(old.arrived ? {} : { events: initialEvents, listed: workloads, arrived: true }),
            ...next,
            clock: read(),
        }));
    return { ...state, now, change };
}

export function TimelineScene() {
    const { events, listed, clock, arrived, now, change } = useScene();
    // Draws again without any news.
    const [, setDrawn] = useState(0);
    const [range, setRange] = useState(Number(query.get('range') ?? 900));
    const [live, setLive] = useState(true);
    const [run, setRun] = useState<Run | null>(null);
    const renders = useRef<HTMLOutputElement>(null);
    const count = useRef(0);
    const collector = workloads[0]!;
    const [crowded] = useState(() => (query.has('perf') ? crowd(NOW) : null));
    const act = (event: string, agent: string, outcome?: string) => change({
        events: add(events, now() - 0.5, event, agent, collector, outcome),
    });
    return (
        <>
            <div>
                <button type="button" onClick={() => change()}>New reading</button>
                <button type="button" onClick={() => setDrawn(times => times + 1)}>
                    Draw again
                </button>
                <button type="button" onClick={() => act('agent_registered', 'collector-9')}>
                    Start a replica
                </button>
                <button type="button" onClick={() => act('agent_terminated', 'collector-9', 'failed')}>
                    Fail a replica
                </button>
                <button type="button" onClick={() => act('agent_terminated', 'collector-6', 'cancelled')}>
                    Stop a replica
                </button>
                <button type="button" onClick={() => change({
                    listed: listed.filter(item => item.name !== 'cleanup'),
                    events: events.filter(item => item.data.workload !== 'cleanup'),
                })}>Remove cleanup</button>
                <button type="button" onClick={() => change({
                    listed: listed.filter(item => item.workload_type !== 'job'),
                    events: events.filter(item => item.data.workload_type !== 'job'),
                })}>Remove the jobs</button>
                <button type="button" onClick={() => change({
                    listed: [...listed, workload('forecaster')],
                    events: add(events, now() - 60, 'agent_registered', 'forecaster-1',
                        workload('forecaster')),
                })}>Add a workload</button>
                <button type="button" onClick={() => setLive(on => !on)}>Toggle live</button>
                {query.has('auto') && <Auto change={change} />}
                {query.has('links') && <Pair add={events => change(events)}
                    events={events} listed={listed} now={now} />}
                {query.has('links') && <Waiting add={next => change(next)}
                    events={events} listed={listed} now={now} />}
            </div>
            <Choice label="Range" options={RANGES} value={String(range)}
                onChange={value => { setRange(Number(value)); change(); }} />
            <p>
                <output data-testid="renders" ref={renders}>0</output>{' '}
                <output data-testid="read">{run?.id ?? 'none'}</output>
            </p>
            <ReadingProvider value={arrived ? clock.local : undefined}>
            <Profiler id="timeline" onRender={() => {
                count.current += 1;
                if (renders.current) renders.current.textContent = String(count.current);
            }}>
                <Timeline groups={crowded ?? drawn(events, listed, clock.engine, range)}
                    workloads={listed} clock={clock} range={range} live={live} onRead={setRun}
                    link={query.has('links') ? (name, className) => (
                        listed.some(item => item.name === name)
                            ? <a href="#" className={className}>{name}</a> : null
                    ) : undefined} />
            </Profiler>
            {late && <EventList events={arrived ? [{ seq: 1, time: '14:12', text: 'read' }] : []} />}
            </ReadingProvider>
        </>
    );
}

/** A Deployment of two replicas, the first of which ends before the range. */
function Pair({ events, listed, now, add: change }: {
    events: HistoryEvent[]; listed: Workload[]; now: () => number;
    add: (next: { events?: HistoryEvent[]; listed?: Workload[] }) => void;
}) {
    const pair = workload('pair', { desired_replicas: 2 });
    const tell = (all: HistoryEvent[], ago: number, event: string, agent: string) =>
        add(all, now() - ago, `agent_${event}`, agent, pair);
    return (
        <>
            <button type="button" onClick={() => change({
                listed: [...listed, pair],
                events: tell(tell(events, 1500, 'registered', 'pair-1'),
                    1400, 'registered', 'pair-2'),
            })}>Add a pair</button>
            <button type="button" onClick={() => change({
                events: tell(events, 1000, 'terminated', 'pair-1'),
            })}>Retire the first of the pair</button>
            <button type="button" onClick={() => change({
                listed: listed.filter(item => item.name !== 'pair'),
            })}>Forget the pair</button>
        </>
    );
}

/** A Deployment that only waits for a slot, above the others, until it gets one. */
function Waiting({ events, listed, now, add: change }: {
    events: HistoryEvent[]; listed: Workload[]; now: () => number;
    add: (next: { events?: HistoryEvent[]; listed?: Workload[] }) => void;
}) {
    const waiting = workload('waiting', { queued: 1 });
    return (
        <>
            <button type="button" onClick={() => change({ listed: [waiting, ...listed] })}>
                Add a waiting workload
            </button>
            <button type="button" onClick={() => change({
                events: add(events, now() - 1, 'agent_registered', 'waiting-1', waiting),
            })}>Give it a slot</button>
            <button type="button" onClick={() => change({
                listed: listed.filter(item => item.name !== 'waiting'),
                events: events.filter(item => item.data.workload !== 'waiting'),
            })}>Remove the waiting workload</button>
            <button type="button" onClick={() => change({
                listed: listed.filter(item => item.name !== 'waiting'),
            })}>Forget the waiting workload</button>
        </>
    );
}

/** A reading every two seconds, for watching it move. */
function Auto({ change }: { change: () => void }) {
    const latest = useRef(change);
    latest.current = change;
    useState(() => setInterval(() => latest.current(), 2000));
    return null;
}
