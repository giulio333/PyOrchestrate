import { type RefObject, useLayoutEffect } from 'react';

export const focusHeading = () => document.querySelector('h1')?.focus();

function focusLost(): boolean {
    const { activeElement, body } = document;
    return !activeElement || activeElement === body;
}

// Later than what goes: the heading that stays may not be there yet, and what
// replaces the page may have taken the focus itself, as the token field does.
function focusIfLost(): void {
    if (focusLost()) focusHeading();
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

/** The others of the list of `item`, the closest first; of two as close, the one after. */
function neighbours(item: Element): Element[] {
    const all = [...item.parentElement!.children];
    const at = all.indexOf(item);
    const away = (place: number) => Math.abs(place - at) - (place > at ? 0.5 : 0);
    return all.map((other, place) => ({ other, far: away(place) }))
        .filter(({ other }) => other !== item)
        .sort((a, b) => a.far - b.far)
        .map(({ other }) => other);
}

/**
 * When `item` of a list goes with the focus in it, the focus goes to the button
 * of the closest one left, and with none to the heading. Nothing scrolls, unless
 * the whole page is left.
 */
export function useNeighbourAfter(item: RefObject<HTMLElement | null>): void {
    useLayoutEffect(() => {
        const element = item.current!;
        return () => {
            if (!element.contains(document.activeElement)) return;
            const near = neighbours(element);
            const page = element.closest('main')!;
            queueMicrotask(() => {
                if (!focusLost()) return;
                const left = near.find(other => other.isConnected)?.querySelector('button');
                (left ?? document.querySelector('h1'))
                    ?.focus({ preventScroll: page.isConnected });
            });
        };
    }, [item]);
}
