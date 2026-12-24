// The lines stay at the last one until someone reads up.
import { type RefObject, useCallback, useLayoutEffect, useRef, useState } from 'react';
import { type LogsState, newSince } from '../../api/logs';

/** As close to the end as this is at the end, in pixels. */
const NEAR = 24;

/**
 * What to show in `box`, which scrolls: `state`, always at its end, or what there was
 * when it was held still. Other `filters` are followed again.
 */
export function useFollowing(
    box: RefObject<HTMLElement | null>, state: LogsState, filters: string,
) {
    const [held, setHeld] = useState<{ filters: string; state: LogsState } | null>(null);
    const kept = held?.filters === filters ? held.state : null;
    const shown = kept ?? state;
    const paused = kept !== null;
    // Where the box was, to tell a scroll up from the room that lines take.
    const top = useRef(0);
    const toEnd = useCallback(() => {
        const element = box.current;
        if (!element) return;
        element.scrollTop = element.scrollHeight;
        top.current = element.scrollTop;
    }, [box]);
    useLayoutEffect(() => {
        if (!paused) toEnd();
    }, [shown.items, paused, toEnd]);
    useLayoutEffect(() => {
        const element = box.current;
        if (!element || paused) return;
        // Another width breaks the lines elsewhere, and another height shows fewer.
        const observer = new ResizeObserver(toEnd);
        observer.observe(element);
        for (const child of element.children) observer.observe(child);
        return () => observer.disconnect();
    }, [box, paused, toEnd]);

    const pause = () => setHeld({ filters, state: shown });
    const onScroll = () => {
        const { scrollTop, scrollHeight, clientHeight } = box.current!;
        const up = scrollTop < top.current - 1;
        top.current = scrollTop;
        if (up && !paused && scrollHeight - clientHeight - scrollTop > NEAR) pause();
    };
    return {
        shown, paused, fresh: kept ? newSince(kept, state) : 0, onScroll,
        toggle: paused ? () => setHeld(null) : pause,
    };
}
