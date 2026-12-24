// What the agents write, as it comes.
import { useMemo, useRef } from 'react';
import { isOffline } from '../../api/client';
import type { LogFilters, LogsState } from '../../api/logs';
import { useEngine, useLogs } from '../../api/queries';
import { type EngineState, engineNow } from '../../api/state';
import { Button } from '../../ui/Button';
import hidden from '../../ui/hidden.module.css';
import { useHeadingAfter } from '../focus';
import pages from '../Overview.module.css';
import { Bar } from './Bar';
import { useLogFilters } from './filters';
import { Lines } from './Lines';
import styles from './Logs.module.css';
import { useFollowing } from './useFollowing';
import { counted, emptyWords } from './words';

type SetFilters = ReturnType<typeof useLogFilters>['set'];

const NONE: LogFilters = { workload: '', agent: '', level: '', text: '' };

/** The errors and the warnings there were, of any level chosen; nothing where there is none. */
function Counts({ last, onErrors }: { last?: LogsState['last']; onErrors: () => void }) {
    const { errors = 0, warnings = 0 } = last ?? {};
    return (
        <>
            <div className={styles.counts} data-testid="counts">
                {errors > 0 && (
                    <button type="button" className={styles.errors} onClick={onErrors}>
                        {counted(errors, 'error')}
                    </button>
                )}
                {errors > 0 && warnings > 0 && ' · '}
                {warnings > 0 && counted(warnings, 'warning')}
            </div>
            <p role="status" className={hidden.hidden}>{errors > 0 && counted(errors, 'error')}</p>
        </>
    );
}

/** In place of the lines. It goes with the focus that its button may have. */
function Empty({ state, filters, data, onClear }: {
    state: LogsState; filters: LogFilters; data: EngineState; onClear: () => void;
}) {
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    const { text, hint, clear } = emptyWords(state, filters, data);
    return (
        <div ref={box} className={styles.empty}>
            <p>{text}</p>
            {hint && <p className={pages.hint}>{hint}</p>}
            {clear && <Button onClick={onClear}>Clear filters</Button>}
        </div>
    );
}

function Read({ state, filters, onFilter, data }: {
    state: LogsState; filters: LogFilters; onFilter: SetFilters; data: EngineState;
}) {
    const box = useRef<HTMLDivElement>(null);
    const { shown, paused, fresh, toggle, onScroll } =
        useFollowing(box, state, JSON.stringify(filters));
    // The clock of a later reading changes only how the days are named.
    const now = engineNow(data);
    const day = new Date(now * 1000).toDateString();
    const today = useMemo(() => now, [day]);
    return (
        <>
            <Bar filters={filters} onFilter={onFilter} data={data} paused={paused} fresh={fresh}
                onToggle={toggle} />
            {shown.items.length
                ? <Lines box={box} state={shown} filters={filters} today={today} onScroll={onScroll} />
                : <Empty state={shown} filters={filters} data={data} onClear={() => onFilter(NONE)} />}
        </>
    );
}

export function Logs() {
    const { data } = useEngine();
    const { filters, set } = useLogFilters();
    const { data: state, error } = useLogs(filters);
    // The Shell shows the page only with data. Not made again for another orchestrator, as
    // others are: the reading would be lost, and what it says of a new start with it.
    if (!data) return null;
    const refusal = error && !isOffline(error) ? error.message : undefined;
    return (
        <main className={styles.page}>
            <div className={styles.head}>
                <h1 tabIndex={-1}>Logs</h1>
                <Counts last={state?.last} onErrors={() => set({ level: 'error' })} />
            </div>
            {refusal !== undefined && (
                <div className={styles.empty}>
                    <p>The logs cannot be shown</p>
                    <p className={pages.hint}>{refusal}</p>
                </div>
            )}
            {state && <Read state={state} filters={filters} onFilter={set} data={data} />}
            {/* Without an answer it is asked again, and the Shell says that nothing answers. */}
            {!state && refusal === undefined && (
                <div className={styles.empty}><p>Reading the lines</p></div>
            )}
        </main>
    );
}
