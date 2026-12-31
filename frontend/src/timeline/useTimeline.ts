// What every drawing of the runs needs: the time that passes, what leaves, the focus.
import type { FocusEvent } from 'react';
import type { EngineState } from '../api/state';
import { useReducedMotion, useSettled } from '../ui/motion';
import { useKeptFocus } from './focus';
import { useGlide } from './glide';
import { useLingering } from './linger';
import type { Group, Run } from './runs';

export interface Drawn {
    groups: Group[];
    clock: EngineState['clock'];
    /** When the history begins, null or left out when none of it was dropped;
     * said, and nothing concluded from an empty range, when that is within it. */
    since?: number | null;
    /** Seconds shown, ending now. */
    range: number;
    /** False when the orchestrator does not answer: time stands still. */
    live: boolean;
    /** The run under the pointer or the focus, null when it leaves. */
    onRead(run: Run | null): void;
}

/** The range in words: `15 minutes`, `hour`, `6 hours`. */
export function lastWords(seconds: number): string {
    if (seconds < 3600) return `${seconds / 60} minutes`;
    return seconds === 3600 ? 'hour' : `${seconds / 3600} hours`;
}

export function useTimeline({ groups, clock, since = null, range, live, onRead }: Drawn) {
    const reduced = useReducedMotion();
    const settled = useSettled();
    const { section, focus, blur } = useKeptFocus(onRead);
    const { t0, now, sliding } = useGlide(
        section, { clock, range, moving: live && !reduced }, settled);
    const kept = useLingering(groups, { sliding, still: !settled });
    return {
        kept, times: { t0, now, range }, sliding,
        // Dropped from within the range: nobody knows whether anything ran in it.
        cut: since !== null && since > clock.engine - range ? since : null,
        section: {
            ref: section,
            'aria-label': 'Runs over time',
            'data-settled': settled || undefined,
            'data-sliding': sliding || undefined,
            onPointerLeave: () => onRead(null),
            onFocus: (event: FocusEvent) => focus(event.target),
            onBlur: (event: FocusEvent) => {
                if (!event.currentTarget.contains(event.relatedTarget)) blur();
            },
        },
    };
}
