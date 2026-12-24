// The lines stay at the last one until someone reads up.
import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react';
import { type LogFilters, type LogsState, newSince } from '../../api/logs';

/** As close to the end as this is at the end, in pixels. */
const NEAR = 24;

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

    const pause = () => setHeld({ filters, state: shown });
    const onScroll = () => {
        const { scrollTop, scrollHeight, clientHeight } = box.current!;
        const away = scrollHeight - clientHeight - scrollTop > NEAR;
        if (!paused && away && scrollTop < end.current) pause();
    };
    return {
        shown, paused, fresh: kept ? newSince(kept, state) : 0, onScroll,
        toggle: paused ? () => setHeld(null) : pause,
    };
}
