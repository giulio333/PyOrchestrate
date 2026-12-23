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
}

/** What is shown of `events`, and the way to show older ones. */
function useWindow(events: HistoryEvent[], filters: string) {
    const [held, setHeld] = useState<Held | null>(null);
    const current = held?.filters === filters ? held : null;
    const start = shownFrom(events, current?.from ?? null);
    const newest = current?.newest ?? events.at(-1)?.seq ?? 0;
    if (!current && events.length) setHeld({ filters, from: events[start]!.seq, newest });
    // The first of those added takes the focus: the button moves far below.
    const added = useRef<number | null>(null);
    const showOlder = () => {
        added.current = events[start - 1]!.seq;
        setHeld({ filters, newest, from: older(events, start) });
    };
    return { start, newest, added, showOlder };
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
    onOnly: (agent: string) => void;
}

export const HistoryList = memo(function HistoryList(props: HistoryListProps) {
    const { events, filters, today, onOnly } = props;
    const { start, newest, added, showOlder } = useWindow(events, filters);
    const shown = events.slice(start).reverse();
    const [chosen, setChosen] = useState<number | null>(null);
    const open = shown.some(item => item.seq === chosen) ? chosen : null;
    const box = useRef<HTMLDivElement>(null);
    const mark = useStillRow(box, open, filters);
    const toggle = useCallback((seq: number, row: Element) => {
        mark(seq, row);
        setChosen(old => (old === seq ? null : seq));
    }, [mark]);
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
                        onToggle={toggle} onOnly={onOnly} />
                ))}
            </ol>
            {start > 0 && (
                <div className={styles.older}><Button onClick={showOlder}>Show older</Button></div>
            )}
        </div>
    );
});
