import { type RefObject, useEffect, useLayoutEffect, useRef } from 'react';

const topOf = (element: Element) => element.getBoundingClientRect().top;

/**
 * The field in use stays where it is on the screen, whatever is drawn above it: a
 * notice, or on a narrow page the whole column with the button, once there is a draft.
 */
export function useStillField(form: RefObject<HTMLElement | null>) {
    const field = useRef<{ element: Element; top: number } | null>(null);
    const hold = (element: Element | null) => {
        field.current = element && { element, top: topOf(element) + window.scrollY };
    };
    useLayoutEffect(() => {
        const { element, top } = field.current ?? {};
        if (!element?.isConnected || top === undefined) return;
        const moved = topOf(element) + window.scrollY - top;
        const before = topOf(element) - moved;
        // Out of sight, nothing is being read there.
        if (moved && before > 0 && before < window.innerHeight) {
            window.scrollBy({ top: moved, behavior: 'instant' });
        }
        hold(element);
    });
    useEffect(() => {
        const box = form.current!;
        const enter = (event: FocusEvent) => hold(event.target as Element);
        const measure = () => hold(field.current?.element ?? null);
        box.addEventListener('focusin', enter);
        window.addEventListener('resize', measure);
        return () => {
            box.removeEventListener('focusin', enter);
            window.removeEventListener('resize', measure);
        };
    }, [form]);
}
