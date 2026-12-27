// Small builders of what the engine tells, for the tests of runs and headline.
import type { Agent, HistoryEvent, Workload } from '../api/types';

/** 2026-12-23 12:00:00 UTC, on an edge of every slice the tests use. */
export const T = 1_798_027_200;

const ID = '09e32f41-e9bc-4607-8f9a-97aa71424e88';

export function workload(name: string, changes: Partial<Workload> = {}): Workload {
    return {
        name, workload_id: ID, workload_type: 'deployment', desired_replicas: 1,
        queued: 0, starting: 0, active: 1, ready: 1, stopping: 0, available: 1,
        result: null, attempts_started: 1, next_retry_delay: null, reason: null,
        spec_version: 1, template_revision: 1,
        instance_revisions: [{ revision: 1, instances: 1 }],
        start: null, runs_started: null, edited_since_run: null, progress: null,
        ...changes,
    };
}

export function job(name: string, changes: Partial<Workload> = {}): Workload {
    return workload(name, {
        workload_type: 'job', desired_replicas: null,
        start: 'auto', runs_started: 1, edited_since_run: false, ...changes,
    });
}

export function live(name: string, of: string, changes: Partial<Agent> = {}): Agent {
    return {
        agent_name: name, workload: of, revision: 1, alive: true,
        lifecycle_state: 'ready', started: true, in_queue: false,
        class_name: 'Collector', config: null,
        ...changes,
    };
}

/** A history in the making: every event gets the next seq. */
export function log() {
    const events: HistoryEvent[] = [];
    const add = (t: number, event_name: string, agent: string, data: Record<string, string>) => {
        const seq = events.length + 1;
        events.push({ seq, t_wall: t, event_name, agent, severity: 'INFO', data });
    };
    const about = (of: Workload, revision: number) => ({
        workload: of.name,
        workload_id: of.workload_id,
        workload_type: of.workload_type,
        revision: String(revision),
    });
    return {
        events,
        add,
        start(t: number, agent: string, of: Workload, revision = 1) {
            add(t, 'agent_registered', agent, about(of, revision));
        },
        end(t: number, agent: string, of: Workload, outcome = 'cancelled', revision = 1) {
            const reason: Record<string, string> = outcome === 'failed' ? { reason: 'boom' } : {};
            add(t, 'agent_terminated', agent, { ...about(of, revision), outcome, ...reason });
        },
    };
}
