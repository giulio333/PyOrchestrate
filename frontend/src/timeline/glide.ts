// The time of the timeline. Lines are placed against a base `t0` that changes
// with a reading; between readings only `--shift`, how far the clock has gone
// past it, is written at each frame, without drawing again.
import { type RefObject, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { type EngineState, engineNow } from '../api/state';
import { duration } from '../ui/motion';

interface Asked {
    clock: EngineState['clock'];
    range: number;
    /** False when time is not to pass between readings. */
    moving: boolean;
}

interface Base extends Asked {
    t0: number;
    sliding: boolean;
    /** Counts the changes of range, to time each slide from its start. */
    slides: number;
}

const nowOf = ({ clock, moving }: Asked) => (moving ? engineNow({ clock }) : clock.engine);

/** The base after what was asked has changed; `shift` is what is on screen. */
function rebase(old: Base, asked: Asked, shift: number, animate: boolean): Base {
    const now = nowOf(asked);
    if (asked.range !== old.range) {
        // The shift stays as it is, so only `left` and `width` are left to slide.
        const t0 = asked.moving ? now - (shift / 100) * asked.range : now;
        return { ...asked, t0, sliding: animate, slides: old.slides + 1 };
    }
    // A reading must not cut a slide short: the base waits for its end.
    const held = old.sliding && asked.moving && animate;
    return { ...asked, t0: held ? old.t0 : now, sliding: held, slides: old.slides };
}

/** Writes `--shift` on the element at each frame while `running`. */
function useFrames(write: () => void, back: () => void, running: boolean) {
    const latest = useRef(write);
    const returned = useRef(back);
    useLayoutEffect(() => {
        latest.current = write;
        returned.current = back;
        write();
    });
    useEffect(() => {
        if (!running) return;
        let frame = 0;
        const step = () => {
            latest.current();
            frame = requestAnimationFrame(step);
        };
        const follow = () => {
            cancelAnimationFrame(frame);
            if (!document.hidden) step();
        };
        const shown = () => {
            // Drawn again at once: after a long absence the shift would carry
            // the whole drawing out of sight.
            if (!document.hidden) flushSync(returned.current);
            follow();
        };
        follow();
        document.addEventListener('visibilitychange', shown);
        return () => {
            document.removeEventListener('visibilitychange', shown);
            cancelAnimationFrame(frame);
        };
    }, [running]);
}

export function useGlide(
    element: RefObject<HTMLElement | null>, asked: Asked, animate: boolean,
) {
    const [base, setBase] = useState<Base>(() =>
        ({ ...asked, t0: nowOf(asked), sliding: false, slides: 0 }));
    const written = useRef(0);
    const { clock, range, moving } = asked;
    // Used in this very pass: the lines must know of a slide before they draw,
    // or what the new range leaves out would be dropped instead of sliding.
    let current = base;
    if (base.clock !== clock || base.range !== range || base.moving !== moving) {
        current = rebase(base, asked, written.current, animate);
        setBase(current);
    }
    useEffect(() => {
        if (!base.sliding) return;
        const timer = setTimeout(() => setBase(old =>
            ({ ...old, t0: nowOf(old), sliding: false })),
        duration('--time-slide') + 40);
        return () => clearTimeout(timer);
    }, [base.sliding, base.slides]);
    useFrames(() => {
        const shift = (100 * (nowOf(base) - base.t0)) / base.range;
        written.current = shift;
        element.current?.style.setProperty('--shift', shift.toFixed(5));
    }, () => setBase(old => ({ ...old, t0: nowOf(old) })), moving && !base.sliding);
    return { t0: current.t0, now: nowOf(asked), sliding: current.sliding };
}
