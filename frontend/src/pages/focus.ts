import { type RefObject, useLayoutEffect } from 'react';

export const focusHeading = () => document.querySelector('h1')?.focus();

// Later than what goes: the heading that stays may not be there yet, and what
// replaces the page may have taken the focus itself, as the token field does.
function focusIfLost(): void {
    const { activeElement, body } = document;
    if (!activeElement || activeElement === body) focusHeading();
}

/** When `box` goes with the focus in it, the focus goes to the heading left. */
export function useHeadingAfter(box: RefObject<HTMLElement | null>): void {
    useLayoutEffect(() => {
        const element = box.current!;
        return () => {
            if (element.contains(document.activeElement)) queueMicrotask(focusIfLost);
        };
    }, [box]);
}
