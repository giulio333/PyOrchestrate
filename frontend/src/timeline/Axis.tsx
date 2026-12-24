import { type CSSProperties, useLayoutEffect, useRef } from 'react';
import { time } from '../ui/format';
import styles from './Timeline.module.css';
import { percent, ticks } from './scale';

interface AxisProps { t0: number; now: number; range: number; sliding: boolean }

/** Where a label would reach the one of now, in percent of the width of a line. */
function useEdge() {
    const axis = useRef<HTMLDivElement>(null);
    useLayoutEffect(() => {
        const element = axis.current!;
        const measure = () => {
            const [track, now] = [element.firstElementChild!, element.lastElementChild!];
            const { width } = track.getBoundingClientRect();
            if (!width) return;
            // Two labels of the same length, less the space before the one of now.
            const taken = 2 * now.getBoundingClientRect().width - 8;
            element.style.setProperty('--edge', String(100 * (1 - taken / width)));
        };
        measure();
        const observer = new ResizeObserver(measure);
        observer.observe(element);
        return () => observer.disconnect();
    }, []);
    return axis;
}

/** The times of the ticks, and during a slide those of before, on their way out. */
function useTicks({ now, range, sliding }: AxisProps) {
    // A tick that has just passed the left edge stays while its label fades.
    const current = [...new Set([...ticks(now - range / 50, range), ...ticks(now, range)])];
    const before = useRef(current);
    useLayoutEffect(() => {
        if (!sliding) before.current = current;
    });
    const gone = sliding ? before.current.filter(t => !current.includes(t)) : [];
    return [...current, ...gone].filter(t => t <= now).sort((a, b) => a - b)
        .map(t => ({ t, gone: gone.includes(t) }));
}

export function Axis(props: AxisProps) {
    const { t0, now, range } = props;
    const axis = useEdge();
    const labels = useTicks(props);
    return (
        <div ref={axis} className={styles.axis} aria-hidden="true" data-axis>
            <div className={styles.ticks}>
                <div className={styles.track}>
                    {labels.map(({ t, gone }) => (
                        <span key={t} className={`${styles.tick} ${gone ? styles.gone : ''}`}
                            style={{
                                left: `${percent(t, t0, range)}%`,
                                '--at': percent(t, t0, range),
                            } as CSSProperties}>
                            {/* The clock alone: a date on each would not fit. */}
                            {time(t, t)}
                        </span>
                    ))}
                </div>
            </div>
            <b className={styles.now}>{time(now, now)}</b>
        </div>
    );
}
