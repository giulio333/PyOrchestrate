// What happened, in sentences, or every event as it was recorded: newest on top.
import { useMemo, useRef, useState } from 'react';
import { useCalls, useEngine } from '../api/queries';
import { CALL, type EngineState, engineNow } from '../api/state';
import type { HistoryEvent } from '../api/types';
import { Button } from '../ui/Button';
import { Choice } from '../ui/Choice';
import { Digits } from '../ui/Digits';
import { time } from '../ui/format';
import { Headline } from '../ui/Headline';
import hidden from '../ui/hidden.module.css';
import { useFilters } from './filters';
import { useHeadingAfter } from './focus';
import { about, namesNone, nothing, rememberRows, type Row } from './happened';
import { HistoryFilters } from './HistoryFilters';
import { HistoryList } from './HistoryList';
import type { Open } from './HistoryRow';
import styles from './History.module.css';
import { matching, typeCounts } from './shownEvents';
import pages from './Overview.module.css';

const VIEWS = [
    { value: 'happened', label: 'What happened' },
    { value: 'all', label: 'Every event' },
];

function count(events: number | null) {
    if (events === null) return 'Calls';
    if (!events) return 'No events';
    return <><Digits value={events} /> {events === 1 ? 'event' : 'events'}</>;
}

/** What matches, said when the filters change and not when events do. */
function Said({ filters, words }: { filters: string; words: string }) {
    const [said, setSaid] = useState({ filters, words: '' });
    if (said.filters !== filters) setSaid({ filters, words });
    return (
        <p role="status" data-testid="said" className={hidden.hidden}>
            {/* Drawn anew, so the same figure is said again. */}
            <span key={said.filters}>{said.words}</span>
        </p>
    );
}

function words(events: number | null, filtered: boolean): string {
    if (events === null) return '';
    if (!events) return filtered ? 'No events match' : 'No events';
    return `${events} ${events === 1 ? 'event' : 'events'}`;
}

/** In place of the list. It goes with whatever in it had the focus. */
function Empty({ text, onClear }: { text: string; onClear?: () => void }) {
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box}>
            <p className={pages.hint}>{text}</p>
            {onClear && (
                <div className={styles.older}><Button onClick={onClear}>Clear filters</Button></div>
            )}
        </div>
    );
}

type Filters = ReturnType<typeof useFilters>;

// The same one, so that what is memoised on it is not made again.
const NONE: HistoryEvent[] = [];

/**
 * The rows of the view, once when an event is new and not at every reading. `calls` are
 * those to the Services when they are chosen, and `kept` how many there are otherwise.
 */
function useRows(
    events: HistoryEvent[], calls: HistoryEvent[] | null, kept: number,
    { view, agent, type }: Filters,
) {
    const all = view === 'all';
    const [rowsOf] = useState(rememberRows);
    const told = useMemo(() => (all ? [] : rowsOf(events)), [events, all, rowsOf]);
    const ofAgent = useMemo(
        () => (all ? matching(events, agent, null) : NONE), [events, agent, all]);
    const ownCalls = useMemo(() => calls && matching(calls, agent, null), [calls, agent]);
    const others = ownCalls ? ownCalls.length : kept;
    const counts = useMemo(() => typeCounts(ofAgent, type, others), [ofAgent, type, others]);
    const rows = useMemo<Row[]>(() => (all
        ? (ownCalls ?? matching(ofAgent, '', type)).map(item => ({ seq: item.seq, place: item.seq, events: [item] }))
        : about(told, agent)), [all, ofAgent, ownCalls, type, told, agent]);
    const size = useMemo(() => rows.reduce((sum, row) => sum + row.events.length, 0), [rows]);
    return { rows, size, counts, any: all ? kept > 0 || events.length > 0 : told.length > 0 };
}

function Loaded({ data, now, away }: { data: EngineState; now: number; away?: string }) {
    const filters = useFilters();
    const { view, agent, type, set, only } = filters;
    const { events, since, callsKept } = data;
    const all = view === 'all';
    const chosen = type === CALL;
    const calls = useCalls(data.instance, chosen);
    const reading = chosen && !calls?.events;
    const { rows, size: matched, counts, any } = useRows(
        events, calls?.events ?? null, callsKept, filters);
    const size = reading ? null : matched;
    const [first] = calls ? calls.events ?? NONE : events;
    // The clock of a later reading changes only how the days are named.
    const day = new Date(now * 1000).toDateString();
    const today = useMemo(() => now, [day]);
    const [open, setOpen] = useState<Open | null>(null);
    const key = JSON.stringify([view, agent, type]);
    const filtered = any && Boolean(agent || type !== null);
    const choose = (value: string) => {
        if (value === 'all') return set({ view: value });
        // The name of a replica asks for nothing here. A removed workload has rows yet.
        const names = [...data.workloads.map(item => item.name),
            ...events.flatMap(item => item.data.workload ?? [])];
        set({ view: null, ...(namesNone(agent, names) && { agent: null }) });
    };
    return (
        <main className={styles.page}>
            <div className={styles.head}>
                <Headline title="History" quiet
                    note={first && `Since ${time(first.t_wall, now)}`}>
                    {count(size)}
                </Headline>
                <Said filters={key} words={words(size, filtered)} />
                <div className={styles.view}>
                    <Choice label="View" options={VIEWS} value={view} onChange={choose} />
                </div>
            </div>
            <HistoryFilters filters={filters} counts={counts} />
            <div className={styles.list}>
                {reading ? (
                    <p className={pages.hint}>
                        {calls?.failure ? `The calls cannot be read: ${calls.failure}`
                            : 'Reading the calls…'}
                    </p>
                ) : rows.length ? (
                    <HistoryList rows={rows} all={all} filters={key} today={today} away={away}
                        open={open} onOpen={setOpen} onOnly={only} />
                ) : (
                    <Empty text={filtered ? 'No events match' : nothing(all ? null : since)}
                        onClear={filtered ? () => set({ agent: null, type: null }) : undefined} />
                )}
                {all && type === null && callsKept > 0 && (
                    <p className={pages.hint}>
                        The calls to the Services are not in this list: choose {CALL}.
                    </p>
                )}
                {type === 'agent_heartbeat' && rows.length > 0 && (
                    <p className={pages.hint}>
                        Only the last two heartbeats of each agent are kept.
                    </p>
                )}
            </div>
        </main>
    );
}

export function History() {
    const { data, error } = useEngine();
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator is another page: nothing of the old one is kept open. The
    // day goes on also while it is not read.
    return (
        <Loaded key={data.instance} data={data} now={engineNow(data)} away={error?.message} />
    );
}
