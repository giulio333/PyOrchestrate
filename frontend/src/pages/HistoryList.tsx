// The rows that match the filters, by day, the newest on top, 200 at a time.
import { memo, useCallback, useId, useLayoutEffect, useRef, useState } from 'react';
import type { HistoryEvent } from '../api/types';
import { Button } from '../ui/Button';
import { day, event, recorded } from '../ui/format';
import { useSettled } from '../ui/motion';
import { type Row, sentence } from './happened';
import styles from './History.module.css';
import { HistoryRow, type Open, rowAt } from './HistoryRow';
import pages from './Overview.module.css';
import { older, shownFrom } from './shownEvents';
import { useStillRow } from './stillRow';

// More rows than a screen has: thousands moving at once would stop the page.
const ENTERING = 20;

interface Held {
    filters: string;
    /** The oldest row shown. */
    from: number;
    /** The newest there was: those after it enter on top. */
    newest: number;
    /** A row that the next filters must show, however old. */
    keep?: number;
}

/** What is shown of `rows`, and the way to show older ones. */
function useWindow(rows: Row[], filters: string) {
    const [held, setHeld] = useState<Held | null>(null);
    const current = held?.filters === filters ? held : null;
    let start = shownFrom(rows, current?.from ?? null);
    if (!current) {
        const kept = rows.findIndex(item => item.seq === held?.keep);
        if (kept >= 0) start = Math.min(start, kept);
    }
    const newest = current?.newest ?? rows.at(-1)?.seq ?? 0;
    if (!current && rows.length) setHeld({ filters, from: rows[start]!.seq, newest });
    const showOlder = () => setHeld({ filters, newest, from: older(rows, start) });
    const keep = useCallback(
        (seq: number) => setHeld(old => old && { ...old, keep: seq }), []);
    return { start, newest, showOlder, keep };
}

/** The rows of each day, the order of both as given. */
function byDay(rows: Row[]): [string, Row[]][] {
    const days = new Map<string, Row[]>();
    for (const row of rows) {
        const date = new Date(row.events[0]!.t_wall * 1000).toDateString();
        const own = days.get(date);
        if (own) own.push(row);
        else days.set(date, [row]);
    }
    return [...days];
}

/** The row open of those shown: in the other view its event may be in another. */
function findOpen(shown: Row[], open: Open | null, all: boolean) {
    if (!open) return null;
    const seq = all ? open.event : open.row;
    const row = shown.find(({ events }) => events.some(item => item.seq === seq));
    return row ? { row, event: open.event } : null;
}

export interface HistoryListProps {
    /** Those that match, oldest first; never empty. */
    rows: Row[];
    /** The rows are the events as they were recorded. */
    all: boolean;
    /** Changes when the view or the filters do. */
    filters: string;
    /** A time of today, to name the days. */
    today: number;
    /** What is open: kept by the page, which outlives the list. */
    open: Open | null;
    onOpen: (open: Open | null) => void;
    /** False when nothing has changed. */
    onOnly: (agent: string) => boolean;
    /** Why the orchestrator is not read: the notice of it moves the rows. */
    away?: string;
}

export const HistoryList = memo(function HistoryList(props: HistoryListProps) {
    const { rows, all, filters, today, open, onOpen, onOnly } = props;
    const { start, newest, showOlder, keep } = useWindow(rows, filters);
    const shown = rows.slice(start).reverse();
    const opened = findOpen(shown, open, all);
    const box = useRef<HTMLDivElement>(null);
    const id = useId();
    // The row that takes the focus once drawn, for the button that had it is far or gone.
    const next = useRef<number | null>(null);
    useLayoutEffect(() => {
        if (next.current === null) return;
        const row = box.current!.querySelector<HTMLElement>(`${rowAt(next.current)} > button`);
        // Not there yet: the address changes a drawing later.
        if (!row) return;
        row.focus({ preventScroll: true });
        next.current = null;
    });
    const mark = useStillRow(box, opened && rowAt(opened.row.seq), filters);
    const choose = useCallback((to: Open | null, at: string, pressed: Element) => {
        mark(at, pressed);
        onOpen(to);
    }, [mark, onOpen]);
    const only = useCallback(({ agent, seq }: HistoryEvent) => {
        if (!onOnly(agent!)) return;
        keep(seq);
        // Among every event it is a row of its own, open as it was here.
        onOpen({ row: seq, event: seq });
        // The button stays there, with the focus unless it is Safari, which gives none.
        if (!all || !box.current!.contains(document.activeElement)) next.current = seq;
    }, [all, onOnly, onOpen, keep]);
    // Nothing moves around a row that is open.
    const moves = useSettled() && opened === null;
    const entering = new Set(moves ? shown.slice(0, ENTERING).map(row => row.seq) : []);
    return (
        <div ref={box} data-testid="events">
            {byDay(shown).map(([date, own], at) => (
                <section key={date} className={styles.day}>
                    <h2 className={pages.heading} id={`${id}${at}`}>
                        {day(own[0]!.events[0]!.t_wall, today)}
                    </h2>
                    <ol aria-labelledby={`${id}${at}`}>
                        {own.map(row => {
                            const { seq, events } = row;
                            return (
                                <HistoryRow key={seq} first={events[0]!} count={events.length}
                                    // One alone may have none, among every event.
                                    sentence={events.length > 1 ? sentence(row)
                                        : (all ? recorded : event)(events[0]!)}
                                    all={all} opened={opened?.row.seq === seq ? opened : null}
                                    entering={seq > newest && entering.has(seq)}
                                    onOpen={choose} onOnly={only} />
                            );
                        })}
                    </ol>
                </section>
            ))}
            {start > 0 && (
                <div className={styles.older}>
                    <Button onClick={() => {
                        next.current = rows[start - 1]!.seq;
                        showOlder();
                    }}>Show older</Button>
                </div>
            )}
        </div>
    );
});
