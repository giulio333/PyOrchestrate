// The lines stay at the newest one, on top, until someone reads down.
import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react';
import { type LogFilters, type LogsState, newSince } from '../../api/logs';

/** As close to the top as this is at the top, in pixels. */
const NEAR = 24;

/**
 * For how long a scroll under way may still move the box once it is let go, in
 * milliseconds: that of a key goes on by itself, and setting `scrollTop` does not stop it.
 */
const LEFTOVER_MS = 500;

/**
 * What to show in `box`, which scrolls: `state`, always at its top, or what there was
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
    const toTop = useCallback(() => {
        if (box.current) box.current.scrollTop = 0;
    }, [box]);
    // What is new comes above, and the browser would keep in place what was in sight.
    useLayoutEffect(() => {
        if (!paused) toTop();
    }, [shown.items, paused, toTop]);

    // Until then the box is moved by what is left of a scroll, and not by someone.
    const leftover = useRef(0);
    const pause = () => setHeld({ filters, state: shown });
    const resume = () => {
        leftover.current = performance.now() + LEFTOVER_MS;
        setHeld(null);
    };
    const onScroll = () => {
        const { scrollTop } = box.current!;
        // Below zero where the box bounces.
        if (paused || scrollTop <= 0) return;
        if (performance.now() < leftover.current) toTop();
        else if (scrollTop > NEAR) pause();
    };
    /** Someone moves the box again, with the wheel, a key or the pointer. */
    const onReach = () => { leftover.current = 0; };
    return {
        shown, paused, fresh: kept ? newSince(kept, state) : 0, onScroll, onReach,
        toggle: paused ? resume : pause,
    };
}
