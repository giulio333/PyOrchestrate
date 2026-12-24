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

/** A Deployment as a manifest writes it: what a person wrote may have any shape. */
export interface DeploymentView {
    agent?: unknown;
    replicas?: unknown;
    config?: Record<string, Setting>;
    configRefs?: Record<string, { configMap?: unknown; key?: unknown }>;
}

export interface RouteView {
    path?: unknown;
    service?: unknown;
    capabilities?: unknown[];
}

/** A manifest with the values of its configuration marked with their type. */
export interface ManifestView {
    orchestrator?: Record<string, unknown>;
    configMaps?: Record<string, Record<string, Setting>>;
    deployments?: Record<string, DeploymentView>;
    services?: Record<string, { workload?: unknown }>;
    gateway?: { routes?: RouteView[] };
}

/** What a manifest cannot hold: only the program sets it. */
export interface CodeOnly {
    path: string[];
    /** null when the value is not to be shown. */
    text: string | null;
}

/** `boolean`, `integer`, `float`, `string`, or `yaml` for any other type. */
export type Kind = string;

export interface AgentClass {
    config: Record<string, Kind>;
    /** Whether each one has side effects. */
    capabilities: Record<string, boolean>;
}

/** What the console reads of `GET /api/manifest`. */
export interface ManifestState {
    instance: string;
    generation: number;
    yaml: string;
    view: ManifestView;
    agents: Record<string, AgentClass>;
    code_only: CodeOnly[];
    /** The HTTP gateway while it runs, also without any Route; null when it is off. */
    gateway: { port: number } | null;
    can_apply: boolean;
    /** Why nothing can be applied. */
    read_only: string | null;
}

/** One difference between a manifest and what is running, as the server tells it. */
export interface ManifestChange {
    /** `orchestrator`, `configMap`, `deployment`, `service` or `route`. */
    kind: string;
    name: string;
    /** `create`, `update`, `delete`, or `rollout` when replicas are replaced. */
    action: string;
    detail: string;
}
