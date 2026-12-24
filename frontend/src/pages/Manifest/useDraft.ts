import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useSyncExternalStore } from 'react';
import { type DraftStore, storeOf } from './store';

/** The draft of this console, the same for whoever asks. */
export function useDraft() {
    const store = storeOf(useQueryClient());
    return { store, state: useSyncExternalStore(store.subscribe, store.shown) };
}

/** What the orchestrator is at for this page; what else changes draws nothing. */
export function useBusy() {
    const store = storeOf(useQueryClient());
    return useSyncExternalStore(store.subscribe, () => store.shown().busy);
}

/**
 * Whether the press is on what the page shows, and may become a click. A scrollbar
 * is of its element too, beside what that shows; that of the window is of no element
 * of the page.
 */
function isOnContent({ target, clientX, clientY }: PointerEvent): boolean {
    if (!(target instanceof Element) || !target.closest('main')) return false;
    const { left, top } = target.getBoundingClientRect();
    const { clientLeft, clientTop, clientWidth, clientHeight } = target;
    // Inline, it has no width of its own, and no scrollbar.
    return !clientWidth || (clientX - left - clientLeft < clientWidth
        && clientY - top - clientTop < clientHeight);
}

/**
 * While the pointer is down what is drawn stands still. Leaving a field to press a
 * button sends an edit, and its answer may come before the click has ended.
 */
export function useStillUnderPointer(store: DraftStore) {
    useEffect(() => {
        const down = (event: PointerEvent) => {
            // The list of a select covers the page, and may swallow the end of the press.
            const opens = event.target instanceof HTMLSelectElement;
            if (event.button === 0 && !opens && isOnContent(event)) store.hold();
        };
        // After the click, which comes after the pointer is up.
        const up = () => setTimeout(store.release);
        const left = (event: Event) => { if (event.target === window) up(); };
        const ends = ['pointerup', 'pointercancel', 'contextmenu', 'keydown'];
        window.addEventListener('pointerdown', down, true);
        window.addEventListener('blur', left);
        for (const name of ends) window.addEventListener(name, up, true);
        return () => {
            window.removeEventListener('pointerdown', down, true);
            window.removeEventListener('blur', left);
            for (const name of ends) window.removeEventListener(name, up, true);
            store.release();
        };
    }, [store]);
}
