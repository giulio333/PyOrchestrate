// The failures of a Deployment that comes back only to fail again, told in one row.
import type { HistoryEvent } from '../api/types';
import { sameId } from '../timeline/runs';
import type { Row } from './happened';
import { OPEN_S } from './headline';
import { isStart, outcome } from './replacements';

// The longest pause before a retry, and a run too short to close the failure before.
const APART = 2 * OPEN_S;

interface Loop {
    row: Row;
    /** Of the last failure. */
    at: number;
    /** The replicas that have failed in it. */
    agents: Set<string>;
}

interface Placed { event: HistoryEvent; row: Row }

const failed = (item: HistoryEvent) => outcome(item) === 'failed' && !isStart(item);

/** Whether the failure goes on with the loop; `start` is that of the run it ends. */
function follows({ row, at, agents }: Loop, item: HistoryEvent, start?: HistoryEvent): boolean {
    const [first] = row.events;
    const { workload_id: id } = first!.data;
    if (id && item.data.workload_id && !sameId(id, item.data.workload_id)) return false;
    // The first failure of another replica goes with one that is open still.
    if (!agents.has(item.agent!)) return item.t_wall - at < OPEN_S;
    return item.t_wall - at < APART
        && start !== undefined && item.t_wall - start.t_wall < OPEN_S;
}

/**
 * The rows, with one for all the failures of a Deployment in a row for the same reason and
 * for the starts between them. It is placed by the last failure, the others by their first
 * event.
 */
export function joinLoops(rows: Row[]): Row[] {
    const all: Placed[] = rows.flatMap(row => row.events.map(event => ({ event, row })))
        .sort((a, b) => a.event.seq - b.event.seq);
    const loops = new Map<string, Loop>();
    const starts = new Map<string, Placed>();
    for (const { event, row } of all) {
        const { agent, data } = event;
        if (agent === null || data.workload_type === 'job') continue;
        if (isStart(event)) starts.set(agent, { event, row });
        if (!failed(event)) continue;
        const key = JSON.stringify([data.workload, data.reason]);
        const loop = loops.get(key);
        const start = starts.get(agent);
        if (!loop || !follows(loop, event, start?.event)) {
            loops.set(key, { row, at: event.t_wall, agents: new Set([agent]) });
            continue;
        }
        // The first start of a replica is news of its own, one after a failure is not.
        if (start && loop.agents.has(agent)) {
            start.row.events = start.row.events.filter(item => item !== start.event);
            loop.row.events.push(start.event);
        }
        row.events = [];
        loop.row.events.push(event);
        loop.row.place = event.seq;
        loop.at = event.t_wall;
        loop.agents.add(agent);
    }
    const kept = rows.filter(({ events }) => events.length);
    for (const row of kept) {
        row.events.sort((a, b) => a.seq - b.seq);
        row.seq = row.events[0]!.seq;
        // One of a single event, or of a scale that lost its first.
        if (!isLoop(row)) row.place = row.seq;
    }
    return kept.sort((a, b) => a.place - b.place);
}

/** Whether the row is of failures one after the other. */
export const isLoop = ({ events }: Row): boolean => events.filter(failed).length > 1;
