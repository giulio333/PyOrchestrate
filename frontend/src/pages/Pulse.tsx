// The small drawing beside the title of the Overview: how many agents ran, when some
// failed, and in words the worker slots, the failures and the changes of the range.
import { type FocusEvent, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import type { EngineState } from '../api/state';
import { Cross } from '../ui/Cross';
import { Digits } from '../ui/Digits';
import styles from './Pulse.module.css';
import { ceiling, curve, momentOf, type Slice } from './slices';

interface PulseProps {
    slices: Slice[];
    slots: EngineState['slots'];
    /** The replicas and the Jobs that no slot is left for. */
    waiting: number;
    now: number;
    /** The index of the part that is read, -1 for none. */
    at: number;
    /** The end of the part under the pointer or the focus, null when it leaves. */
    onRead(to: number | null): void;
}

function Sum({ mark, tone, children }: {
    mark?: ReactNode; tone?: 'bad' | 'soft'; children: ReactNode;
}) {
    return (
        <li className={tone && styles[tone]}>
            <span className={styles.sign} aria-hidden="true">{mark}</span>
            <span>{children}</span>
        </li>
    );
}

/** What the drawing counts, in words. */
function Sums({ slices, slots, waiting }: Pick<PulseProps, 'slices' | 'slots' | 'waiting'>) {
    const failed = slices.reduce((sum, slice) => sum + slice.failed.length, 0);
    const changed = slices.reduce((sum, slice) => sum + slice.changed.length, 0);
    return (
        <ul className={styles.sums}>
            <Sum mark={<span className={styles.live} />}>
                <Digits value={slots.used} /> of {slots.total} slots
            </Sum>
            {waiting > 0 && <Sum tone="soft"><Digits value={waiting} /> waiting</Sum>}
            <Sum mark={failed > 0 && <Cross />} tone={failed > 0 ? 'bad' : 'soft'}>
                {failed > 0 ? <Digits value={failed} /> : 'No'} {failed === 1 ? 'failure' : 'failures'}
            </Sum>
            <Sum tone="soft">
                {changed > 0 ? <Digits value={changed} /> : 'No'} {changed === 1 ? 'change' : 'changes'}
            </Sum>
        </ul>
    );
}

/** Where the parts fall on the drawing, in percent of its sides. */
function placing(slices: Slice[], total: number) {
    const top = ceiling(slices, total);
    // Each part is told by its end, so the last one is at now.
    const x = (i: number) => ((i + 1) / slices.length) * 100;
    const y = (count: number) => 100 - (count / top) * 100;
    const start: [number, number] = [0, y(slices[0]!.before)];
    const ends = slices.map(({ count }, i): [number, number] => [x(i), y(count)]);
    return { x, y, line: `M0 ${start[1]} ${curve([start, ...ends])}` };
}

/** What moves over the drawing: the pointer, a finger or the arrows. */
function useReading({ slices, at, onRead }: Pick<PulseProps, 'slices' | 'at' | 'onRead'>) {
    const last = slices.length - 1;
    const read = (i: number) => onRead(slices[Math.min(last, Math.max(0, i))]!.to);
    const follow = ({ currentTarget, clientX }: PointerEvent) => {
        const { left, width } = currentTarget.getBoundingClientRect();
        read(Math.round(((clientX - left) / width) * slices.length) - 1);
    };
    return {
        onPointerMove: follow,
        onPointerDown: follow,
        onPointerLeave: () => onRead(null),
        onFocus: ({ currentTarget }: FocusEvent) => {
            // A press gives the focus too, and has already said which.
            if (currentTarget.matches(':focus-visible')) read(last);
        },
        onBlur: () => onRead(null),
        onKeyDown: (event: KeyboardEvent) => {
            const from = at < 0 ? last : at;
            const to = { ArrowLeft: from - 1, ArrowRight: from + 1, Home: 0, End: last }[event.key];
            if (to === undefined) return;
            event.preventDefault();
            read(to);
        },
    };
}

export function Pulse({ slices, slots, waiting, now, at, onRead }: PulseProps) {
    const { x, y, line } = placing(slices, slots.total);
    const last = slices.length - 1;
    const reading = useReading({ slices, at, onRead });
    const most = Math.max(3, ...slices.map(({ failed }) => failed.length));
    const shown = slices[at];
    const { fact, note } = momentOf(shown ?? slices[last]!, now);
    return (
        <div className={styles.pulse}>
            <div className={styles.plot} role="slider" tabIndex={0} aria-label="Agents over time"
                aria-valuemin={0} aria-valuemax={last} aria-valuenow={shown ? at : last}
                aria-valuetext={`${fact}. ${note}`} {...reading}>
                <div className={styles.over}>
                    <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                        <path className={styles.fill} d={`${line} V100 H0 Z`} />
                        <path className={styles.line} d={line} />
                    </svg>
                    <span className={styles.now} style={{ top: `${y(slices[last]!.count)}%` }} />
                    {shown && <span className={styles.guide} style={{ left: `${x(at)}%` }} />}
                    {shown && (
                        <span className={styles.here} style={{ left: `${x(at)}%`, top: `${y(shown.count)}%` }} />
                    )}
                </div>
                {slices.map(({ key, failed }, i) => failed.length > 0 && (
                    <span key={key} className={styles.failed}
                        style={{ left: `${x(i)}%`, height: 5 + (failed.length / most) * 11 }} />
                ))}
            </div>
            <Sums slices={slices} slots={slots} waiting={waiting} />
        </div>
    );
}
