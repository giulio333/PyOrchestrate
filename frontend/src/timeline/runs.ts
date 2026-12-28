// Turn the history of the orchestrator into runs, and runs into rows. Every
// function is pure, and expects the runs in the order `buildRuns` gives them.
import type { Agent, HistoryEvent, Workload } from '../api/types';

/** One attempt of one agent; `from` is null when the history no longer has it. */
export interface Run {
    id: string;
    agent: string;
    workload: string;
    workloadId: string | null;
    isJob: boolean;
    revision: number | null;
    from: number | null;
    to: number | null;
    outcome: 'failed' | 'done' | 'stopped' | null;
    reason: string | null;
}

export interface Row {
    /** The index of the row in its group, the same when rows around it go. */
    place: number;
    runs: Run[];
}

export interface Group {
    name: string;
    isJob: boolean;
    waiting: number;
    rows: Row[];
    folded: number;
}

// Runs of a row that fit together in one of these parts of the range look alike.
const SLICES = 200;

/** Whether two identifiers agree; the history may end them with `...`. */
export function sameId(a: string, b: string): boolean {
    const cutA = a.endsWith('...');
    const cutB = b.endsWith('...');
    if (!cutA && !cutB) return a === b;
    const partA = cutA ? a.slice(0, -3) : a;
    const partB = cutB ? b.slice(0, -3) : b;
    return (cutA && partB.startsWith(partA)) || (cutB && partA.startsWith(partB));
}

type Identity = Omit<Run, 'from' | 'to' | 'outcome' | 'reason'>;

function identity(id: string, agent: string, data: HistoryEvent['data']): Identity {
    return {
        id,
        agent,
        workload: data.workload!,
        workloadId: data.workload_id ?? null,
        isJob: data.workload_type === 'job',
        revision: data.revision === undefined ? null : Number(data.revision),
    };
}

/** The outcome of an end, from the word the orchestrator has for it. */
export function outcomeOf(told: string): 'failed' | 'done' | 'stopped' {
    if (told.startsWith('fail')) return 'failed';
    return told.startsWith('succ') ? 'done' : 'stopped';
}

function finish(run: Run, event: HistoryEvent): void {
    run.to = event.t_wall;
    run.outcome = outcomeOf(event.data.outcome ?? '');
    run.reason = event.data.reason ?? null;
}

/** An agent alive now that no event tells about. */
function unheard(agent: Agent & { workload: string }): Run {
    return {
        id: `${agent.agent_name}#?`, agent: agent.agent_name, workload: agent.workload,
        workloadId: null, isJob: false, revision: agent.revision,
        from: null, to: null, outcome: null, reason: null,
    };
}

interface Found {
    open: Map<string, Run>;
    known: Set<string>;
    started: Run[];
    /** Ended runs whose start the history has forgotten. */
    orphans: Run[];
}

function register(found: Found, event: HistoryEvent, agent: string): void {
    if (event.data.workload === undefined) return;
    const previous = found.open.get(agent);
    // Its end was lost.
    if (previous) Object.assign(previous, { to: event.t_wall, outcome: 'stopped' });
    const run: Run = {
        ...identity(`${agent}#${event.seq}`, agent, event.data),
        from: event.t_wall, to: null, outcome: null, reason: null,
    };
    found.started.push(run);
    found.open.set(agent, run);
    found.known.add(agent);
}

function terminate(found: Found, event: HistoryEvent, agent: string): void {
    const run = found.open.get(agent);
    if (run) {
        finish(run, event);
        found.open.delete(agent);
        return;
    }
    const { workload, workload_id, workload_type, revision } = event.data;
    if (!workload || !workload_id || !workload_type || !revision) return;
    const id = found.known.has(agent) ? `${agent}#?${event.seq}` : `${agent}#?`;
    const orphan: Run = {
        ...identity(id, agent, event.data),
        from: null, to: null, outcome: null, reason: null,
    };
    finish(orphan, event);
    found.orphans.push(orphan);
    found.known.add(agent);
}

// The same order in every browser, whatever its language.
const byAgent = (a: Run, b: Run) => (a.agent < b.agent ? -1 : a.agent > b.agent ? 1 : 0);

/**
 * The runs the history tells of, and those of the agents it says nothing about.
 * First come the runs without a start, by agent name so that one which ends
 * keeps its row, then the others by the `seq` of their registration.
 */
export function buildRuns(events: HistoryEvent[], agents: Agent[]): Run[] {
    const found: Found = { open: new Map(), known: new Set(), started: [], orphans: [] };
    for (const event of events) {
        if (event.agent === null) continue;
        if (event.event_name === 'agent_registered') register(found, event, event.agent);
        if (event.event_name === 'agent_terminated') terminate(found, event, event.agent);
    }
    const alive = agents.filter((agent): agent is Agent & { workload: string } =>
        agent.alive && agent.workload !== null && !found.known.has(agent.agent_name));
    const startless = [...found.orphans, ...alive.map(unheard)].sort(byAgent);
    return [...startless, ...found.started];
}

/** The workload of the run, also when the history has cut its name. */
function workloadOf(run: Run, workloads: Map<string, Workload>): Workload | undefined {
    const exact = workloads.get(run.workload);
    if (exact || !run.workload.endsWith('...')) return exact;
    const matching = [...workloads.values()].filter(workload =>
        sameId(run.workload, workload.name)
        && (run.workloadId === null || sameId(run.workloadId, workload.workload_id)));
    return matching.length === 1 ? matching[0] : undefined;
}

/**
 * Give the run the row where its agent ran last, so a retry follows its
 * failure; else the first row free when it starts; else a new one.
 */
function place(rows: Row[], run: Run): void {
    const { from } = run;
    const own = rows.find(row => {
        const last = row.runs.at(-1)!;
        return last.agent === run.agent && last.to !== null;
    });
    const free = own ?? (from === null ? undefined : rows.find(row => {
        const { to } = row.runs.at(-1)!;
        return to !== null && to <= from;
    }));
    if (free) free.runs.push(run);
    else rows.push({ place: rows.length, runs: [run] });
}

/** Whether `next` is of the same workload: a Job run again is another one. */
export const retries = ({ workloadId }: Run, next: Run): boolean =>
    workloadId === null || next.workloadId === null || sameId(workloadId, next.workloadId);

/**
 * In the pause before a retry what is queued waits for its time, not for a slot, and
 * what depends on a workload that is not there waits for that one.
 */
export function slotWaiters({ queued, next_retry_delay, waiting_for }: Workload): number {
    return next_retry_delay === null && !waiting_for?.length ? queued : 0;
}

/** One group for each workload, then one for each name only the runs have. */
export function arrange(runs: Run[], workloads: Workload[]): Group[] {
    const listed = new Map(workloads.map(workload => [workload.name, workload]));
    const groups = new Map<string, Group>(workloads.map(workload => [workload.name, {
        name: workload.name, isJob: workload.workload_type === 'job',
        waiting: slotWaiters(workload), rows: [], folded: 0,
    }]));
    for (const run of runs) {
        const name = workloadOf(run, listed)?.name ?? run.workload;
        let group = groups.get(name);
        if (!group) {
            group = { name, isJob: run.isJob, waiting: 0, rows: [], folded: 0 };
            groups.set(name, group);
        }
        if (!listed.has(name)) group.isJob ||= run.isJob;
        place(group.rows, run);
    }
    return [...groups.values()];
}

/** How to draw the run, `workload` being the one that has its name now. */
export function runKind(run: Run, workload: Workload | undefined): 'current' | 'past' | 'job' {
    if (workload) {
        // A newer revision of a Job is for its next run: this one is still the last.
        const older = workload.workload_type !== 'job'
            && run.revision !== null && run.revision < workload.template_revision;
        const replaced = run.workloadId !== null
            && !sameId(run.workloadId, workload.workload_id);
        if (older || replaced) return 'past';
    }
    const isJob = workload ? workload.workload_type === 'job' : run.isJob;
    return isJob ? 'job' : 'current';
}

/** Of the ended runs within one slice keep the last, a failed one first. */
function thin(runs: Run[], width: number): Run[] {
    const sliceOf = ({ from, to }: Run) => {
        if (from === null || to === null) return null;
        const slice = Math.floor(from / width);
        return slice === Math.floor(to / width) ? slice : null;
    };
    const shown = new Map<number, Run>();
    for (const run of runs) {
        const slice = sliceOf(run);
        if (slice === null) continue;
        if (run.outcome === 'failed' || shown.get(slice)?.outcome !== 'failed') {
            shown.set(slice, run);
        }
    }
    return runs.filter(run => {
        const slice = sliceOf(run);
        return slice === null || shown.get(slice) === run;
    });
}

/** What there is to draw of the last `range` seconds. */
export function visible(groups: Group[], now: number, range: number): Group[] {
    const since = now - range;
    const overlaps = (run: Run) =>
        (run.to ?? now) >= since && (run.from ?? since) <= now;
    return groups
        .map(group => ({
            ...group,
            rows: group.rows
                .map(row => ({
                    place: row.place,
                    // Thinned first, or a hidden run would return when its
                    // neighbour leaves the range.
                    runs: thin(row.runs, range / SLICES).filter(overlaps),
                }))
                .filter(row => row.runs.length > 0),
        }))
        .filter(group => group.rows.length > 0 || group.waiting > 0);
}

/** The rows with a failure, or with a revision newer than the oldest shown. */
function notable(rows: Row[]): Set<Row> {
    let oldest = Infinity;
    for (const row of rows) {
        for (const { revision } of row.runs) {
            if (revision !== null && revision < oldest) oldest = revision;
        }
    }
    return new Set(rows.filter(row => row.runs.some(run =>
        run.outcome === 'failed' || (run.revision !== null && run.revision > oldest))));
}

/** Leave out the rows beyond the limits, counting them in `folded`. */
export function collapse(
    groups: Group[],
    limits: { perGroup: number; total: number } = { perGroup: 12, total: 40 },
): Group[] {
    const important = new Set<Row>();
    for (const group of groups) for (const row of notable(group.rows)) important.add(row);
    const first = (rows: Row[]) => [
        ...rows.filter(row => important.has(row)),
        ...rows.filter(row => !important.has(row)),
    ];
    const candidates = groups.flatMap(group => first(group.rows).slice(0, limits.perGroup));
    const kept = new Set(first(candidates).slice(0, limits.total));
    return groups.map(group => {
        const rows = group.rows.filter(row => kept.has(row));
        return { ...group, rows, folded: group.rows.length - rows.length };
    });
}
