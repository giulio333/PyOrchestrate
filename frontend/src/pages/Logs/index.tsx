// What the agents write, as it comes.
import { useLayoutEffect, useMemo, useRef } from 'react';
import type { LogFilters, LogsState } from '../../api/logs';
import { useEngine, useLogs } from '../../api/queries';
import { type EngineState, engineNow } from '../../api/state';
import { Button } from '../../ui/Button';
import { Digits } from '../../ui/Digits';
import { Headline } from '../../ui/Headline';
import hidden from '../../ui/hidden.module.css';
import { Notice } from '../../ui/Notice';
import { useHeadingAfter } from '../focus';
import pages from '../Overview.module.css';
import { Bar } from './Bar';
import { sameFilters, useLogFilters } from './filters';
import { Lines } from './Lines';
import styles from './Logs.module.css';
import { useFollowing } from './useFollowing';
import { counted, emptyWords } from './words';

type SetFilters = ReturnType<typeof useLogFilters>['set'];

const NONE: LogFilters = { workload: '', agent: '', level: '', text: '' };

/** The errors and the warnings there were, of any level chosen. */
function Counts({ last, onErrors }: { last: LogsState['last']; onErrors: () => void }) {
    const { errors, warnings } = last;
    return (
        <span className={styles.counts} data-testid="counts">
            {errors > 0 && (
                <button type="button" className={styles.errors} onClick={onErrors}>
                    {counted(errors, 'error')}
                </button>
            )}
            {errors > 0 && warnings > 0 && <span className={styles.between}> · </span>}
            {warnings > 0 && (
                <span className={styles.warnings}>{counted(warnings, 'warning')}</span>
            )}
            {!errors && !warnings && 'No errors or warnings'}
        </span>
    );
}

/** How much was written, by those chosen; before it is known, why it is not. */
function Head({ last, refused, onErrors }: {
    last?: LogsState['last']; refused: boolean; onErrors: () => void;
}) {
    const errors = last?.errors ?? 0;
    const fact = last
        ? <><Digits value={last.count} /> {last.count === 1 ? 'line' : 'lines'}</>
        : refused ? 'The logs cannot be shown' : 'Reading the lines';
    return (
        <>
            <Headline title="Logs" quiet compact={last !== undefined}
                tone={errors > 0 ? 'bad' : undefined}
                note={last && last.count > 0 && <Counts last={last} onErrors={onErrors} />}>
                {fact}
            </Headline>
            <p role="status" className={hidden.hidden}>{errors > 0 && counted(errors, 'error')}</p>
        </>
    );
}

/** In place of the lines. It goes with the focus that its button may have. */
function Empty({ state, data, onClear }: {
    state: LogsState; data: EngineState; onClear: () => void;
}) {
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    const { text, hint, clear } = emptyWords(state, data);
    return (
        <div ref={box} className={styles.empty}>
            <p>{text}</p>
            {hint && <p className={pages.hint}>{hint}</p>}
            {clear && <Button onClick={onClear}>Clear filters</Button>}
        </div>
    );
}

function Read({ state, stale, filters, onFilter, data }: {
    state: LogsState;
    /** Nobody knows what came after, and the Shell does not say so. */
    stale: boolean;
    filters: LogFilters;
    onFilter: SetFilters;
    data: EngineState;
}) {
    const box = useRef<HTMLDivElement>(null);
    const { shown, paused, fresh, toggle, onScroll, onReach } = useFollowing(box, state, filters);
    // Those of the filters before are there until the others are read.
    const waiting = stale || !sameFilters(state.filters, filters);
    // The clock of a later reading changes only how the days are named.
    const now = engineNow(data);
    const day = new Date(now * 1000).toDateString();
    const today = useMemo(() => now, [day]);
    return (
        <>
            <Bar filters={filters} onFilter={onFilter} data={data} paused={paused} fresh={fresh}
                onToggle={toggle} />
            <div className={styles.read} data-waiting={waiting || undefined}>
                {shown.items.length
                    ? <Lines box={box} state={shown} today={today} onScroll={onScroll}
                        onReach={onReach} />
                    : <Empty state={shown} data={data} onClear={() => onFilter(NONE)} />}
            </div>
        </>
    );
}

export function Logs() {
    const { data, error: away } = useEngine();
    // Past the header, where it takes the room of the lines: elsewhere nothing scrolls.
    const page = useRef<HTMLElement>(null);
    // What it returns, a promise in some browsers, is not for React.
    useLayoutEffect(() => { void page.current?.scrollIntoView({ behavior: 'instant' }); }, []);
    const { filters, set } = useLogFilters();
    const { data: state, refusal, failure } = useLogs(filters);
    // The Shell shows the page only with data. Not made again for another orchestrator, as
    // others are: the reading would be lost, and what it says of a new start with it.
    if (!data) return null;
    return (
        <main ref={page} className={styles.page}>
            <Head last={state?.last} refused={refusal !== null}
                onErrors={() => set({ level: 'error' })} />
            {refusal !== null && <p className={pages.hint}>{refusal}</p>}
            {/* When nothing answers it is the Shell that says so. */}
            {failure !== null && !away && (
                <div className={styles.notice}>
                    <Notice title="The logs cannot be read now">{failure}</Notice>
                </div>
            )}
            {state && (
                <Read state={state} stale={failure !== null && !away} filters={filters}
                    onFilter={set} data={data} />
            )}
        </main>
    );
}
