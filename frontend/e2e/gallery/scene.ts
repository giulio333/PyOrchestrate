// The orchestrator of the mockup, told as a history the gallery can add to.
import type { HistoryEvent, Workload } from '../../src/api/types';
import { job, log, T, workload } from '../../src/timeline/fake';
import { arrange, buildRuns, collapse, type Group, visible } from '../../src/timeline/runs';

/** 13:12 UTC: the mockup reads 14:12, an hour east. */
export const NOW = T + 72 * 60;
const at = (minute: number, second = 0) => T + 3600 + minute * 60 + second;

export const workloads: Workload[] = [
    workload('collector', { template_revision: 5 }),
    workload('publisher'),
    workload('notifier'),
    job('nightly-report'),
    job('cleanup'),
];
const [collector, publisher, notifier, report, cleanup] = workloads as
    [Workload, Workload, Workload, Workload, Workload];

function history(): HistoryEvent[] {
    const told = log();
    for (const i of [1, 2, 3]) told.start(at(-30), `collector-${i}`, collector, 4);
    for (const i of [1, 2, 3]) {
        told.end(at(6, 30 + i * 20), `collector-${i}`, collector, 'cancelled', 4);
        told.start(at(6, 45 + i * 22), `collector-${i + 3}`, collector, 5);
    }
    // Gone from the last 15 minutes, still within the last hour.
    told.start(at(-30), 'publisher-0', publisher);
    told.end(at(-20), 'publisher-0', publisher, 'failed');
    told.start(at(-19), 'publisher-1', publisher);
    told.end(at(2, 30), 'publisher-1', publisher, 'failed');
    told.start(at(4), 'publisher-2', publisher);
    told.start(at(-30), 'notifier-1', notifier);
    told.start(at(10), 'notifier-2', notifier);
    told.start(at(4, 30), 'nightly-report-1', report);
    told.end(at(5, 56), 'nightly-report-1', report, 'succeeded');
    told.start(at(8, 45), 'cleanup-1', cleanup);
    told.end(at(9, 20), 'cleanup-1', cleanup, 'failed');
    return told.events.sort((a, b) => a.t_wall - b.t_wall);
}

export const initialEvents = history();

/** One more event, after the others. */
export function add(
    events: HistoryEvent[], t: number, event_name: string, agent: string,
    of: Workload, outcome?: string,
): HistoryEvent[] {
    const data: Record<string, string> = {
        workload: of.name, workload_id: of.workload_id, workload_type: of.workload_type,
        revision: String(of.template_revision),
        ...(outcome ? { outcome, reason: outcome === 'failed' ? 'disk full' : '' } : {}),
    };
    const seq = events.length + 1;
    return [...events, { seq, t_wall: t, event_name, agent, severity: 'INFO', data }];
}

export function drawn(
    events: HistoryEvent[], listed: Workload[], now: number, range: number,
): Group[] {
    return collapse(visible(arrange(buildRuns(events, []), listed), now, range));
}

/** 40 rows of 50 runs each, for measuring. */
export function crowd(now: number): Group[] {
    return Array.from({ length: 4 }, (_, g) => ({
        name: `crowd-${g}`, isJob: false, waiting: 0, folded: 0,
        rows: Array.from({ length: 10 }, (_, place) => ({
            place,
            runs: Array.from({ length: 50 }, (_, i) => {
                const from = now - 900 + i * 18 + place / 2;
                const failed = i % 3 === 0;
                return {
                    id: `c${g}-${place}#${i}`, agent: `c${g}-${place}`, workload: `crowd-${g}`,
                    workloadId: null, isJob: false, revision: 1, from,
                    to: i === 49 ? null : from + 12,
                    outcome: i === 49 ? null : failed ? 'failed' as const : 'done' as const,
                    reason: failed ? 'boom' : null,
                };
            }),
        })),
    }));
}
