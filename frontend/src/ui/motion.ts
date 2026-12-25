// When the console may move.
import {
    createContext, createElement, type ReactNode, useCallback, useContext, useEffect, useLayoutEffect, useRef,
    useState, useSyncExternalStore,
} from 'react';

/** The one `view-transition-name`: of the name of a workload, while pages change. */
export const MORPH = 'workload-name';

const REDUCED = '(prefers-reduced-motion: reduce)';

/** Whether the window is as a media query says, now and whenever it changes. */
export function useMedia(asked: string): boolean {
    const watch = useCallback((changed: () => void) => {
        const query = matchMedia(asked);
        query.addEventListener('change', changed);
        return () => query.removeEventListener('change', changed);
    }, [asked]);
    return useSyncExternalStore(watch, () => matchMedia(asked).matches);
}

export const isMotionReduced = () => matchMedia(REDUCED).matches;
export const useReducedMotion = () => useMedia(REDUCED);

/** A duration token in milliseconds; the build may write it in seconds. */
export function duration(token: string): number {
    const value = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
    return parseFloat(value) * (value.endsWith('ms') ? 1 : 1000);
}

/** Whether what is drawn now is of a reading made since the tab was last away. */
const News = createContext(false);

/**
 * `value` is the stamp of the reading being shown, a number that changes at every
 * reading and is undefined before the first. Without it nothing moves.
 */
export function ReadingProvider(
    { value, children }: { value: number | undefined; children: ReactNode },
) {
    // The stamp there was when the tab was last hidden or shown again.
    const [held, setHeld] = useState(() => (document.hidden ? value : undefined));
    const latest = useRef(value);
    useLayoutEffect(() => { latest.current = value; });
    useEffect(() => {
        const hold = () => setHeld(latest.current);
        document.addEventListener('visibilitychange', hold);
        return () => document.removeEventListener('visibilitychange', hold);
    }, []);
    const news = value !== undefined && value !== held;
    return createElement(News.Provider, { value: news }, children);
}

/**
 * False until the first drawing of a reading is on screen, and again from the
 * moment the tab is hidden until the drawing of a new reading is. Transitions are
 * off while it is false: what is already there appears without moving.
 */
export function useSettled(): boolean {
    const reduced = useReducedMotion();
    const news = useContext(News);
    const [settled, setSettled] = useState(false);
    useEffect(() => {
        const hidden = () => { if (document.hidden) setSettled(false); };
        document.addEventListener('visibilitychange', hidden);
        return () => document.removeEventListener('visibilitychange', hidden);
    }, []);
    useEffect(() => {
        if (settled || reduced || !news || document.hidden) return;
        // Two frames: the drawing has been styled by the second.
        let frame = requestAnimationFrame(() => {
            frame = requestAnimationFrame(() => setSettled(true));
        });
        return () => cancelAnimationFrame(frame);
    });
    return settled && !reduced;
}
