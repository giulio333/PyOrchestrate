// The lines stay at the last one until someone reads up.
import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react';
import { type LogFilters, type LogsState, newSince } from '../../api/logs';

/** As close to the end as this is at the end, in pixels. */
const NEAR = 24;

/**
 * For how long a scroll under way may still move the box once it is let go, in
 * milliseconds: that of a key goes on by itself, and setting `scrollTop` does not stop it.
 */
const LEFTOVER_MS = 500;

/**
 * What to show in `box`, which scrolls: `state`, always at its end, or what there was
 * when it was held still. `filters` are those chosen, which `state` may not have yet:
 * others let go of what is held, and so does another reading than the one held.
 */
export function useFollowing(
    box: RefObject<HTMLElement | null>, state: LogsState, filters: LogFilters,
) {
    const [held, setHeld] = useState<{ filters: LogFilters; state: LogsState } | null>(null);
    const kept = held?.filters === filters && held.state.filters === state.filters
        ? held.state : null;
    // Let go for good, or it would be back with the same filters.
    if (held && !kept) setHeld(null);
    const shown = kept ?? state;
    const paused = kept !== null;
    // There is no box without lines.
    const drawn = shown.items.length > 0;
    // Where the box was put last: above it, someone has scrolled up, however slowly.
    const end = useRef(0);
    const toEnd = useCallback(() => {
        const element = box.current;
        if (!element) return;
        element.scrollTop = element.scrollHeight;
        end.current = element.scrollTop;
    }, [box]);
    useLayoutEffect(() => {
        if (!paused) toEnd();
    }, [shown.items, paused, toEnd]);
    useLayoutEffect(() => {
        const element = box.current;
        if (!element || paused || !drawn) return;
        // Another width breaks the lines elsewhere, and another height shows fewer.
        const observer = new ResizeObserver(toEnd);
        observer.observe(element);
        for (const child of element.children) observer.observe(child);
        return () => observer.disconnect();
    }, [box, paused, drawn, toEnd]);

    // Until then the box is moved by what is left of a scroll, and not by someone.
    const leftover = useRef(0);
    const pause = () => setHeld({ filters, state: shown });
    const resume = () => {
        leftover.current = performance.now() + LEFTOVER_MS;
        setHeld(null);
    };
    const onScroll = () => {
        const { scrollTop, scrollHeight, clientHeight } = box.current!;
        if (paused || scrollTop >= end.current) return;
        if (performance.now() < leftover.current) toEnd();
        else if (scrollHeight - clientHeight - scrollTop > NEAR) pause();
    };
    /** Someone moves the box again, with the wheel, a key or the pointer. */
    const onReach = () => { leftover.current = 0; };
    return {
        shown, paused, fresh: kept ? newSince(kept, state) : 0, onScroll, onReach,
        toggle: paused ? resume : pause,
    };
}
