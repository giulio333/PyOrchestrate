// What the orchestrator recorded: every event held, the newest on top.
import { useMemo, useRef } from 'react';
import { useEngine } from '../api/queries';
import type { EngineState } from '../api/state';
import { Button } from '../ui/Button';
import { Digits } from '../ui/Digits';
import { time } from '../ui/format';
import { Headline } from '../ui/Headline';
import { useFilters } from './filters';
import { useHeadingAfter } from './focus';
import { HistoryFilters } from './HistoryFilters';
import { HistoryList } from './HistoryList';
import styles from './History.module.css';
import { matching, typeCounts } from './shownEvents';
import pages from './Overview.module.css';

function count(events: number) {
    if (!events) return 'No events';
    return <><Digits value={events} /> {events === 1 ? 'event' : 'events'}</>;
}

/** In place of the list. It goes with whatever in it had the focus. */
function Empty({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box}>
            <p className={pages.hint}>{filtered ? 'No events match' : 'No events yet'}</p>
            {filtered && (
                <div className={styles.older}><Button onClick={onClear}>Clear filters</Button></div>
            )}
        </div>
    );
}

function Loaded({ data }: { data: EngineState }) {
    const filters = useFilters();
    const { agent, type, set, only } = filters;
    const { events } = data;
    const now = data.clock.engine;
    // Once when an event is new, not at every reading.
    const ofAgent = useMemo(() => matching(events, agent, null), [events, agent]);
    const counts = useMemo(() => typeCounts(ofAgent, type), [ofAgent, type]);
    const shown = useMemo(() => matching(ofAgent, '', type), [ofAgent, type]);
    // The clock of a later reading changes only how yesterday is written.
    const day = new Date(now * 1000).toDateString();
    const today = useMemo(() => now, [day]);
    const filtered = events.length > 0 && Boolean(agent || type !== null);
    return (
        <main className={styles.page}>
            <div className={styles.head}>
                <Headline title="History"
                    note={events[0] && `Since ${time(events[0].t_wall, now)}`}>
                    {count(shown.length)}
                </Headline>
            </div>
            <HistoryFilters filters={filters} counts={counts} />
            <div className={styles.list}>
                {shown.length ? (
                    <HistoryList events={shown} filters={JSON.stringify([agent, type])}
                        today={today} onOnly={only} />
                ) : (
                    <Empty filtered={filtered}
                        onClear={() => set({ agent: null, type: null })} />
                )}
                {type === 'agent_heartbeat' && shown.length > 0 && (
                    <p className={pages.hint}>
                        Only the last two heartbeats of each agent are kept.
                    </p>
                )}
            </div>
        </main>
    );
}

export function History() {
    const { data } = useEngine();
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator is another page: nothing of the old one is kept open.
    return <Loaded key={data.instance} data={data} />;
}
