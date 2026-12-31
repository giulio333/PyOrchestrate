// What is open stays where it is on the screen, whatever arrives above or in it.
import { type RefObject, useCallback, useEffect, useLayoutEffect, useRef } from 'react';

interface Place {
    /** What finds it, or what was pressed inside it. */
    at: string;
    /** From the top of the screen for a row just pressed, else of the document. */
    top: number;
    pressed: boolean;
    filters: string;
    /** The data open in the row, which is what is being read, and its place. */
    data?: { element: Element; top: number };
}

// Between readings the user scrolls, which the place in the document ignores. A
// press may shorten the page and have the browser scroll: the screen shows that.
const topOf = (element: Element, pressed: boolean) =>
    element.getBoundingClientRect().top + (pressed ? 0 : window.scrollY);
const rowOf = (box: Element, at: string | null | undefined) =>
    (at ? box.querySelector(`${at} > button`) : null);
const height = () => document.documentElement.getBoundingClientRect().height;
type Side = 'paddingTop' | 'paddingBottom';
const room = (page: HTMLElement, side: Side) => parseFloat(page.style[side]) || 0;
const scroll = (top: number) => window.scrollTo({ top, behavior: 'instant' });

/** How far what was being read has gone: the data open, else the row. */
function moved(row: Element, before: Place): number {
    const { data } = before;
    if (data?.element.isConnected) return topOf(data.element, false) - data.top;
    return topOf(row, before.pressed) - before.top;
}

/** The place to hold from now on: that of the row open, and of its data. */
function placeOf(box: Element, at: string, filters: string): Place | null {
    const row = rowOf(box, at);
    if (!row) return null;
    const element = box.querySelector(`${at} [data-recorded]`);
    const data = element ? { element, top: topOf(element, false) } : undefined;
    return { at, top: topOf(row, false), pressed: false, filters, data };
}

/** Scroll by `delta`, first making room if the page ends before that, on top or below. */
export function shift(page: HTMLElement, delta: number): void {
    if (!delta) return;
    // Where to scroll to without the room made on top.
    const target = window.scrollY + delta - room(page, 'paddingTop');
    page.style.paddingTop = target < 0 ? `${-target}px` : '';
    const top = Math.max(0, target);
    const short = top - (height() - window.innerHeight);
    if (short > 0) page.style.paddingBottom = `${room(page, 'paddingBottom') + short}px`;
    scroll(top);
}

/** Stop the browser from correcting the scroll, or leave it to it again. */
function anchor(value: '' | 'none'): void {
    // Chrome may go on anchoring with only the root told not to.
    document.documentElement.style.overflowAnchor = value;
    document.body.style.overflowAnchor = value;
}

/** Take back what of that room is off the screen. */
export function trim(page: HTMLElement): void {
    const bottom = room(page, 'paddingBottom');
    if (bottom) {
        const below = Math.max(0, height() - window.innerHeight - window.scrollY);
        page.style.paddingBottom = `${Math.max(0, bottom - below)}px`;
    }
    const top = room(page, 'paddingTop');
    const above = Math.min(top, window.scrollY);
    if (above > 0) {
        const to = window.scrollY - above;
        page.style.paddingTop = `${top - above}px`;
        scroll(to);
    }
}

/** With no row open the page has no room on top, also where that moves it. */
function lower(page: HTMLElement): void {
    const top = room(page, 'paddingTop');
    if (!top) return;
    const to = Math.max(0, window.scrollY - top);
    page.style.paddingTop = '';
    scroll(to);
}

/**
 * Keep what is open in the row that `open` finds in `box` in place from one drawing
 * to the next. The returned function is told of what is about to be opened or closed.
 */
export function useStillRow(
    box: RefObject<HTMLElement | null>, open: string | null, filters: string,
) {
    const place = useRef<Place | null>(null);
    useLayoutEffect(() => {
        const page = box.current!.closest('main')!;
        // The browser would correct the scroll a second time.
        anchor(open === null ? '' : 'none');
        const before = place.current;
        const at = before?.pressed ? before.at : open ?? before?.at;
        const row = rowOf(box.current!, at);
        if (row && before && before.at === at) {
            // Other filters, other rows above, and nothing to correct. Chosen from
            // the row itself, it stays in sight; else the filter pressed does.
            if (before.filters === filters) shift(page, moved(row, before));
            else if (box.current!.contains(document.activeElement)) {
                row.scrollIntoView({ block: 'nearest' });
            }
        } else {
            trim(page);
        }
        if (open === null) lower(page);
        // What is inside the row that is open keeps its place with it.
        place.current = open === null ? null : placeOf(box.current!, open, filters);
    });
    // Another width may move the row: that is where it has to stay from now on.
    useEffect(() => {
        const measure = () => {
            const held = place.current;
            if (held) place.current = placeOf(box.current!, held.at, held.filters);
        };
        window.addEventListener('resize', measure);
        return () => window.removeEventListener('resize', measure);
    }, [box]);
    // What was done to the page goes with the list.
    useLayoutEffect(() => {
        const page = box.current!.closest('main')!;
        return () => {
            page.style.paddingTop = '';
            page.style.paddingBottom = '';
            anchor('');
        };
    }, [box]);
    return useCallback((at: string, pressed: Element) => {
        place.current = { at, top: topOf(pressed, true), pressed: true, filters };
    }, [filters]);
}
