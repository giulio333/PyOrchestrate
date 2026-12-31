// Where a page was scrolled to, for who goes back to it.
import { useEffect, useLayoutEffect } from 'react';
import { useLocation, useNavigationType } from 'react-router';

// By the key that the router gives to each entry of the history.
const places = new Map<string, number>();

// Longer than the reading that a page waits for when it is opened.
const WAIT_MS = 1000;

/**
 * The page may still be waiting for its data, as the Map does, and be too short: it is
 * scrolled again as it grows, until whoever uses it does something.
 */
function goBackTo(top: number): () => void {
    const waiting = new AbortController();
    const { signal } = waiting;
    const stop = () => waiting.abort();
    const growing = new ResizeObserver(() => { if (scrollY !== top) scrollTo(0, top); });
    signal.addEventListener('abort', () => growing.disconnect());
    for (const type of ['wheel', 'touchmove', 'pointerdown', 'keydown']) {
        addEventListener(type, stop, { signal, passive: true });
    }
    setTimeout(stop, WAIT_MS);
    // After the heading has taken the focus of what is gone, which scrolls to it.
    queueMicrotask(() => {
        scrollTo(0, top);
        if (!signal.aborted) growing.observe(document.body);
    });
    return stop;
}

/** A page gone back to is where it was left, and another one starts from its top. */
export function usePlaceOnPage(): void {
    const { key, pathname } = useLocation();
    const back = useNavigationType() === 'POP';
    // Left to itself a browser scrolls while the page before is still there: that one is
    // seen to jump, and a shorter one cannot get to where the other was.
    useEffect(() => { history.scrollRestoration = 'manual'; }, []);
    // When a page goes, before what the next one does: Logs scrolls past the header.
    useLayoutEffect(() => () => scrollTo(0, 0), [pathname]);
    useLayoutEffect(() => {
        const left = back ? places.get(key) : undefined;
        const stop = left === undefined ? undefined : goBackTo(left);
        const keep = () => { places.set(key, scrollY); };
        addEventListener('scroll', keep, { passive: true });
        return () => {
            stop?.();
            removeEventListener('scroll', keep);
        };
    }, [key, back]);
}
