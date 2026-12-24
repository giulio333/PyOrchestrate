// Which starts and stops of a Deployment are of one replica that takes the place of
// another. The events do not say it: a rollout and a scale may come together, and what
// is left without the other half is of the scale.
import type { HistoryEvent } from '../api/types';
import { outcomeOf } from '../timeline/runs';

/** More than any number of seconds: one more pair counts more than all of them closer. */
const PAIR = 1e6;

export const isStart = (item: HistoryEvent): boolean => item.event_name === 'agent_registered';

export const outcome = (end: HistoryEvent) => outcomeOf(end.data.outcome ?? '');

const revision = ({ data }: HistoryEvent) => Number(data.revision);

/**
 * What it is worth that `start` takes the place of `stop`: of an older revision, and
 * at most `within` seconds away. An event that names no revision is of no pair.
 */
function worth(start: HistoryEvent, stop: HistoryEvent, within: number): number {
    const apart = Math.abs(start.t_wall - stop.t_wall);
    return revision(stop) < revision(start) && apart <= within ? PAIR - apart : -Infinity;
}

/**
 * What the pairs are worth at most from start `i` and stop `j` on, both oldest first. Of
 * each start only the stops near it are kept: those before are of no start that follows.
 */
function sums(
    starts: HistoryEvent[], stops: HistoryEvent[], within: number,
): (i: number, j: number) => number {
    const kept: { from: number; best: number[] }[] = [];
    kept[starts.length] = { from: 0, best: [0] };
    const at = (i: number, j: number) => {
        const { from, best } = kept[i]!;
        return best[Math.max(0, Math.min(j - from, best.length - 1))]!;
    };
    let [from, to] = [stops.length, stops.length];
    for (let i = starts.length - 1; i >= 0; i -= 1) {
        const { t_wall } = starts[i]!;
        while (to && stops[to - 1]!.t_wall > t_wall + within) to -= 1;
        while (from && stops[from - 1]!.t_wall >= t_wall - within) from -= 1;
        const best = Array<number>(to - from + 1).fill(at(i + 1, to));
        for (let j = to - 1; j >= from; j -= 1) {
            best[j - from] = Math.max(at(i + 1, j), best[j - from + 1]!,
                worth(starts[i]!, stops[j]!, within) + at(i + 1, j + 1));
        }
        kept[i] = { from, best };
    }
    return at;
}

/**
 * The events of `stretch` that are of a pair, each with the revision its pair brings: as
 * many pairs as there can be, and of those the closest in time. Between equals the
 * first ones are left out, because a scale comes before the rollout it is made with.
 */
export function replacements(stretch: HistoryEvent[], within: number): Map<HistoryEvent, string> {
    const stopped = stretch.filter(item => !isStart(item) && outcome(item) === 'stopped');
    const oldest = Math.min(...stopped.map(revision).filter(Number.isFinite));
    const starts = stretch.filter(item => isStart(item) && revision(item) > oldest);
    const newest = Math.max(...starts.map(revision));
    const stops = stopped.filter(item => revision(item) < newest);
    const best = sums(starts, stops, within);
    const found = new Map<HistoryEvent, string>();
    let [i, j] = [0, 0];
    while (i < starts.length && j < stops.length) {
        const sum = best(i, j);
        if (sum === best(i + 1, j)) i += 1;
        else if (sum === best(i, j + 1)) j += 1;
        else {
            const brings = starts[i]!.data.revision!;
            found.set(starts[i]!, brings).set(stops[j]!, brings);
            i += 1;
            j += 1;
        }
    }
    return found;
}
