import { type RefObject, useEffect, useLayoutEffect, useRef } from 'react';

const CONTROLS = 'a, button, input, select, textarea, label';

/** Where it is in the page, whatever is scrolled. */
const placeOf = (element: Element) => element.getBoundingClientRect().top + window.scrollY;

function isSeen(element: Element, moved: number): boolean {
    const { top, bottom } = element.getBoundingClientRect();
    return bottom - moved > 0 && top - moved < window.innerHeight;
}

/**
 * The field in use in `box` stays where it is on the screen, whatever is drawn above
 * it: a notice, or on a narrow page the whole column with the button, once there is a
 * draft. Not once something else is used: what that brings is what is to be seen.
 */
export function useStillField(box: RefObject<HTMLElement | null>) {
    const field = useRef<{ element: Element; place: number } | null>(null);
    const hold = (element: Element | null) => {
        field.current = element && { element, place: placeOf(element) };
    };
    useLayoutEffect(() => {
        const held = field.current;
        if (!held?.element.isConnected) return;
        const moved = placeOf(held.element) - held.place;
        if (moved && isSeen(held.element, moved)) {
            window.scrollBy({ top: moved, behavior: 'instant' });
        }
        hold(held.element);
    });
    useEffect(() => {
        const inside = (element: Element) => box.current!.contains(element);
        const focused = ({ target }: FocusEvent) => {
            if (target instanceof Element) hold(inside(target) ? target : null);
        };
        // Safari does not give the focus to a button that is pressed.
        const pressed = ({ target }: PointerEvent) => {
            if (target instanceof Element && target.closest(CONTROLS) && !inside(target)) hold(null);
        };
        const measure = () => hold(field.current?.element ?? null);
        window.addEventListener('focusin', focused);
        window.addEventListener('pointerdown', pressed, true);
        window.addEventListener('resize', measure);
        return () => {
            window.removeEventListener('focusin', focused);
            window.removeEventListener('pointerdown', pressed, true);
            window.removeEventListener('resize', measure);
        };
    }, [box]);
}
