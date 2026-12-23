// The clock of the timeline: where a time falls, and which times are labelled.

// Step between two ticks, by the longest range it serves.
const STEPS = [[900, 180], [3600, 900], [21_600, 3600], [86_400, 14_400]] as const;

/** Where `t` falls, `[now - range, now]` going from 0 to 100; not clamped. */
export function percent(t: number, now: number, range: number): number {
    return 100 * (t - (now - range)) / range;
}

/** Seconds to add to `t` to read the local clock. */
function offset(t: number): number {
    return -new Date(t * 1000).getTimezoneOffset() * 60;
}

/** The times within the range that are round on the local clock, oldest first. */
export function ticks(now: number, range: number): number[] {
    const step = (STEPS.find(([longest]) => range <= longest) ?? STEPS[3])[1];
    const since = now - range;
    const found = new Set<number>();
    // Both offsets, when daylight saving changes within the range.
    for (const shift of new Set([offset(since), offset(now)])) {
        for (let k = Math.ceil((since + shift) / step); k * step - shift <= now; k += 1) {
            const t = k * step - shift;
            if (offset(t) === shift) found.add(t);
        }
    }
    return [...found].sort((a, b) => a - b);
}
