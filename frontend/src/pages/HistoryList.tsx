// The events that match the filters, the newest on top, 200 at a time.
import { memo, useCallback, useLayoutEffect, useRef, useState } from 'react';
import type { HistoryEvent } from '../api/types';
import { Button } from '../ui/Button';
import { useSettled } from '../ui/motion';
import styles from './History.module.css';
import { older, shownFrom } from './shownEvents';
import { HistoryRow } from './HistoryRow';
import { useStillRow } from './stillRow';

// More rows than a screen has: thousands moving at once would stop the page.
const ENTERING = 20;

interface Held {
    filters: string;
    /** The oldest event shown. */
    from: number;
    /** The newest there was: those after it enter on top. */
    newest: number;
    /** An event that the next filters must show, however old. */
    keep?: number;
}

/** What is shown of `events`, and the way to show older ones. */
function useWindow(events: HistoryEvent[], filters: string) {
    const [held, setHeld] = useState<Held | null>(null);
    const current = held?.filters === filters ? held : null;
    let start = shownFrom(events, current?.from ?? null);
    if (!current) {
        const kept = events.findIndex(item => item.seq === held?.keep);
        if (kept >= 0) start = Math.min(start, kept);
    }
    const newest = current?.newest ?? events.at(-1)?.seq ?? 0;
    if (!current && events.length) setHeld({ filters, from: events[start]!.seq, newest });
    // The first of those added takes the focus: the button moves far below.
    const added = useRef<number | null>(null);
    const showOlder = () => {
        added.current = events[start - 1]!.seq;
        setHeld({ filters, newest, from: older(events, start) });
    };
    const keep = useCallback(
        (seq: number) => setHeld(old => old && { ...old, keep: seq }), []);
    return { start, newest, added, showOlder, keep };
}

function otherDay(a: number, b: number): boolean {
    return new Date(a * 1000).toDateString() !== new Date(b * 1000).toDateString();
}

export interface HistoryListProps {
    /** Those that match, oldest first; never empty. */
    events: HistoryEvent[];
    /** Changes when the filters do. */
    filters: string;
    today: number;
    /** The row open, by its `seq`: kept by the page, which outlives the list. */
    chosen: number | null;
    onChoose: (chosen: (old: number | null) => number | null) => void;
    /** False when nothing has changed. */
    onOnly: (agent: string) => boolean;
    /** Why the orchestrator is not read: the notice of it moves the rows. */
    away?: string;
}

export const HistoryList = memo(function HistoryList(props: HistoryListProps) {
    const { events, filters, today, chosen, onChoose, onOnly } = props;
    const { start, newest, added, showOlder, keep } = useWindow(events, filters);
    const shown = events.slice(start).reverse();
    const open = shown.some(item => item.seq === chosen) ? chosen : null;
    const box = useRef<HTMLDivElement>(null);
    const mark = useStillRow(box, open, filters);
    const toggle = useCallback((seq: number, row: Element) => {
        mark(seq, row);
        onChoose(old => (old === seq ? null : seq));
    }, [mark, onChoose]);
    const only = useCallback((agent: string, seq: number) => {
        if (onOnly(agent)) keep(seq);
    }, [onOnly, keep]);
    // Nothing moves around a row that is open.
    const moves = useSettled() && open === null;
    useLayoutEffect(() => {
        if (added.current === null) return;
        box.current!.querySelector<HTMLElement>(`li[data-seq="${added.current}"] > button`)
            ?.focus({ preventScroll: true });
        added.current = null;
    });
    const dated = shown.length > 0 && otherDay(shown.at(-1)!.t_wall, today);
    return (
        <div ref={box}>
            <ol aria-label="Events" className={`${styles.events} ${dated ? styles.dated : ''}`}>
                {shown.map((item, place) => (
                    <HistoryRow key={item.seq} event={item} today={today} open={item.seq === open}
                        entering={moves && item.seq > newest && place < ENTERING}
                        onToggle={toggle} onOnly={only} />
                ))}
            </ol>
            {start > 0 && (
                <div className={styles.older}><Button onClick={showOlder}>Show older</Button></div>
            )}
        </div>
    );
});
