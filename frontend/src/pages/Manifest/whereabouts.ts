// Which part of the form is being read, and how to get to another. It is kept outside
// the page, for the index alone to be drawn again while the page scrolls.
import { useSyncExternalStore } from 'react';
import { isMotionReduced } from '../../ui/motion';
import { moveFocus } from '../focus';

// What is this far from the top of the window, or above, is being read.
const LINE = 110;
// Farther than this many windows, a page that scrolls by is only a wait.
const NEAR = 1.5;

/** A section or a resource, and how far it is from the top of the window. */
export interface Placed {
    key: string;
    top: number;
}

/** The window: how high it is, how far it is scrolled, and how far it can be. */
export interface Sight {
    height: number;
    scrolled: number;
    most: number;
}

/**
 * The last of `places`, in the order of the page, to have reached the line. Those at
 * the end of the page can never get to the top: the line goes down to them.
 */
export function readingOf(places: Placed[], { height, scrolled, most }: Sight): string | undefined {
    const stretch = Math.min(height, most);
    const left = Math.min(Math.max(most - scrolled, 0), stretch);
    const line = LINE + (stretch ? 1 - left / stretch : 0) * (height - LINE);
    return (places.findLast(({ top }) => top <= line) ?? places[0])?.key;
}

const farthest = () => document.documentElement.scrollHeight - innerHeight;

/** Where the window will be once `element` is on top, as far as it can get there. */
function endFor(element: HTMLElement): number {
    const margin = parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
    const wanted = scrollY + element.getBoundingClientRect().top - margin;
    return Math.max(0, Math.min(wanted, farthest()));
}

export class Whereabouts {
    current: string | undefined;
    private body: HTMLElement | null = null;
    /** What was gone to, also when it cannot reach the line, and where that leaves the window. */
    private chosen: { key: string; end: number; arrived: boolean } | null = null;
    private frame = 0;
    private readonly listeners = new Set<() => void>();

    readonly subscribe = (listener: () => void) => {
        this.listeners.add(listener);
        return () => { this.listeners.delete(listener); };
    };

    /** Follows the page while the form in `body` is shown. */
    attach(body: HTMLElement): () => void {
        this.body = body;
        const listening = new AbortController();
        const options = { signal: listening.signal, passive: true };
        const moved = () => { this.chosen = null; };
        addEventListener('scroll', this.look, options);
        addEventListener('resize', this.look, options);
        addEventListener('scrollend', this.arrive, options);
        addEventListener('wheel', moved, options);
        addEventListener('touchmove', moved, options);
        this.look();
        return () => {
            listening.abort();
            cancelAnimationFrame(this.frame);
            this.frame = 0;
            this.body = null;
            this.chosen = null;
        };
    }

    /** Once for each frame, when what was drawn has been put in its place. */
    readonly look = () => {
        this.frame ||= requestAnimationFrame(() => {
            this.frame = 0;
            this.follow();
        });
    };

    readonly go = (key: string) => {
        const element = this.places().find(({ dataset }) => dataset.place === key);
        if (!element) return;
        const { top } = element.getBoundingClientRect();
        const isNear = Math.abs(top) <= NEAR * innerHeight;
        this.chosen = { key, end: endFor(element), arrived: false };
        element.scrollIntoView({
            block: 'start', behavior: isNear && !isMotionReduced() ? 'smooth' : 'instant',
        });
        moveFocus(element.querySelector('h2, h3'), { preventScroll: true });
        this.tell(key);
    };

    /** In the order of the page. */
    private places(): HTMLElement[] {
        return [...this.body?.querySelectorAll<HTMLElement>('[data-place]') ?? []];
    }

    /** Something else may have stopped the window before it got there. */
    private readonly arrive = () => {
        if (this.chosen) this.chosen = { ...this.chosen, end: scrollY, arrived: true };
    };

    private follow() {
        const places = this.places();
        const { chosen } = this;
        if (chosen) {
            const isThere = Math.abs(scrollY - chosen.end) < 2;
            const isGone = !places.some(({ dataset }) => dataset.place === chosen.key);
            if (isThere) chosen.arrived = true;
            if (isGone || (chosen.arrived && !isThere)) this.chosen = null;
        }
        this.tell(this.chosen?.key ?? readingOf(
            places.map(element => ({
                key: element.dataset.place!, top: element.getBoundingClientRect().top,
            })),
            { height: innerHeight, scrolled: scrollY, most: farthest() },
        ));
    }

    private tell(key: string | undefined) {
        if (this.current === key) return;
        this.current = key;
        for (const listener of this.listeners) listener();
    }
}

export const useCurrent = (whereabouts: Whereabouts) =>
    useSyncExternalStore(whereabouts.subscribe, () => whereabouts.current);
