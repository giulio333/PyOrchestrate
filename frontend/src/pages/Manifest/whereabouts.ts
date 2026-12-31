// Which part of the form is being read, and how to get to another. It is kept outside
// the page, for the index alone to be drawn again while the page scrolls.
import { useSyncExternalStore } from 'react';
import { isMotionReduced } from '../../ui/motion';
import { moveFocus } from '../focus';

// What is this far from the top of the window, or above, is being read.
const LINE = 110;
// Farther than this many windows, a page that scrolls by is only a wait.
const NEAR = 1.5;
// Longer than a browser takes for the farthest of those.
const JUMP_MS = 1000;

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
const pixels = (length: string) => parseFloat(length) || 0;

/** Where the window is once `element` is on top, or as near to it as it can get. */
function endFor(element: HTMLElement): number {
    const room = pixels(getComputedStyle(element).scrollMarginTop)
        + pixels(getComputedStyle(document.documentElement).scrollPaddingTop);
    const wanted = scrollY + element.getBoundingClientRect().top - room;
    return Math.max(0, Math.min(wanted, farthest()));
}

const isAt = (end: number) => Math.abs(scrollY - end) < 2;

/** Where the page was asked to go. */
interface Jump {
    key: string;
    element: HTMLElement;
    behavior: ScrollBehavior;
    /** The end it was last sent to: what is drawn meanwhile may move it. */
    end: number;
    arrived: boolean;
    /** After this it is not to be carried on, whatever stopped it. */
    until: number;
}

export class Whereabouts {
    current: string | undefined;
    private body: HTMLElement | null = null;
    /** What was gone to is what is read, also when it cannot reach the line. */
    private jump: Jump | null = null;
    private frame = 0;
    /** Opens what is at a place, which is then drawn as high as it is. */
    reveal: (place: string) => void = () => {};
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
        addEventListener('scroll', this.look, options);
        addEventListener('resize', this.look, options);
        for (const type of ['wheel', 'touchmove', 'pointerdown', 'keydown']) {
            addEventListener(type, this.takeOver, options);
        }
        this.look();
        return () => {
            listening.abort();
            cancelAnimationFrame(this.frame);
            this.frame = 0;
            this.body = null;
            this.jump = null;
        };
    }

    /** Once for each frame. */
    private readonly look = () => {
        this.frame ||= requestAnimationFrame(() => {
            this.frame = 0;
            this.follow();
        });
    };

    /**
     * After each drawing, which may have moved what is gone to. To hold the field in use
     * still the page is then scrolled at once, and that stops a jump on its way.
     */
    readonly drawn = () => {
        const { jump } = this;
        if (jump && !jump.arrived && jump.element.isConnected && performance.now() < jump.until) {
            const end = endFor(jump.element);
            if (Math.abs(end - jump.end) >= 1) this.send({ ...jump, end });
        }
        this.look();
    };

    readonly go = (key: string) => {
        // First: near the end of the page, whether it can get on top depends on it.
        this.reveal(key);
        const element = this.places().find(({ dataset }) => dataset.place === key);
        if (!element) return;
        const isNear = Math.abs(element.getBoundingClientRect().top) <= NEAR * innerHeight;
        this.send({
            key, element, behavior: isNear && !isMotionReduced() ? 'smooth' : 'instant',
            end: endFor(element), arrived: false, until: performance.now() + JUMP_MS,
        });
        moveFocus(element.querySelector('h2, h3'), { preventScroll: true });
        this.tell(key);
    };

    private send(jump: Jump) {
        jump.element.scrollIntoView({ block: 'start', behavior: jump.behavior });
        this.jump = { ...jump, arrived: isAt(jump.end) };
    }

    /** Whoever uses the page while it is on its way may be scrolling it elsewhere. */
    private readonly takeOver = () => {
        if (!this.jump?.arrived) this.jump = null;
    };

    /** In the order of the page. */
    private places(): HTMLElement[] {
        return [...this.body?.querySelectorAll<HTMLElement>('[data-place]') ?? []];
    }

    private follow() {
        const { jump } = this;
        if (jump) {
            const isThere = jump.element.isConnected && isAt(endFor(jump.element));
            const isOver = jump.arrived || performance.now() >= jump.until;
            if (isThere) jump.arrived = true;
            else if (isOver || !jump.element.isConnected) this.jump = null;
        }
        this.tell(this.jump?.key ?? readingOf(
            this.places().map(element => ({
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
