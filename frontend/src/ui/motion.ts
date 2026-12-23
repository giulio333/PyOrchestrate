// When the console may move.
import { useEffect, useState, useSyncExternalStore } from 'react';

const REDUCED = '(prefers-reduced-motion: reduce)';

function watch(changed: () => void) {
    const query = matchMedia(REDUCED);
    query.addEventListener('change', changed);
    return () => query.removeEventListener('change', changed);
}

export function useReducedMotion(): boolean {
    return useSyncExternalStore(watch, () => matchMedia(REDUCED).matches);
}

/** A duration token in milliseconds; the build may write it in seconds. */
export function duration(token: string): number {
    const value = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
    return parseFloat(value) * (value.endsWith('ms') ? 1 : 1000);
}

/**
 * False until the first drawing is on screen, and again from the moment the tab
 * is hidden until the first drawing after the return is. Transitions are off
 * while it is false: what is already there appears without moving.
 */
export function useSettled(): boolean {
    const reduced = useReducedMotion();
    const [settled, setSettled] = useState(false);
    useEffect(() => {
        const hidden = () => { if (document.hidden) setSettled(false); };
        document.addEventListener('visibilitychange', hidden);
        return () => document.removeEventListener('visibilitychange', hidden);
    }, []);
    // After every drawing, and not on the return itself: that brings nothing new.
    useEffect(() => {
        if (settled || reduced || document.hidden) return;
        // Two frames: the drawing has been styled by the second.
        let frame = requestAnimationFrame(() => {
            frame = requestAnimationFrame(() => setSettled(true));
        });
        return () => cancelAnimationFrame(frame);
    });
    return settled && !reduced;
}
