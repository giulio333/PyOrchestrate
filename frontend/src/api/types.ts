// What the console reads from the JSON API of pyorchestrate-web.

export interface Workload {
    name: string;
    workload_id: string;
    workload_type: 'deployment' | 'job';
    desired_replicas: number | null;
    queued: number;
    starting: number;
    active: number;
    ready: number;
    stopping: number;
    available: number;
    result: 'succeeded' | 'failed' | 'cancelled' | 'unconfirmed' | null;
    attempts_started: number;
    next_retry_delay: number | null;
    reason: string | null;
    spec_version: number;
    template_revision: number;
    instance_revisions: { revision: number; instances: number }[];
}

interface AgentState {
    workload: string | null;
    revision: number | null;
    alive: boolean;
    lifecycle_state: string;
    started: boolean;
    in_queue: boolean;
}

export interface Agent extends AgentState {
    agent_name: string;
    class_name: string;
    config: Record<string, unknown> | null;
}

/** null where the orchestrator measured nothing and answered "N/A". */
export interface AgentStats extends AgentState {
    name: string;
    pid: number | null;
    uptime: string | null;
    cpu_percent: number | null;
    memory_mb: number | null;
    memory_percent: number | null;
    threads: number | null;
}

export interface HistoryEvent {
    seq: number;
    t_wall: number;
    event_name: string;
    agent: string | null;
    severity: string;
    category?: string;
    data: Record<string, string>;
}

export interface ConsoleInfo {
    version: string;
    socket: string;
    can_scale: boolean;
    can_cancel: boolean;
    can_rerun: boolean;
    read_only: string | null;
}

/** A value of the configuration, as the string it is or as the YAML of another. */
export type Setting = { string: string } | { text: string };

/** What the console reads of `GET /api/manifest`. */
export interface ManifestState {
    view: {
        configMaps?: Record<string, Record<string, Setting>>;
        deployments?: Record<string, {
            agent: string;
            config?: Record<string, Setting>;
            configRefs?: Record<string, { configMap: string; key?: string }>;
        }>;
    };
    code_only: { path: string[]; text: string | null }[];
}
