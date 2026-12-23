import { type RefObject, useLayoutEffect } from 'react';

export const focusHeading = () => document.querySelector('h1')?.focus();

/** When `box` goes with the focus in it, the focus goes to the heading left. */
export function useHeadingAfter(box: RefObject<HTMLElement | null>): void {
    useLayoutEffect(() => {
        const element = box.current!;
        return () => {
            // Later: the heading that stays may not be there yet.
            if (element.contains(document.activeElement)) queueMicrotask(focusHeading);
        };
    }, [box]);
}
