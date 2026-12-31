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
    /** This and the next two are null for a Deployment. */
    start: 'auto' | 'manual' | null;
    /** 0 for a Job that never ran. */
    runs_started: number | null;
    edited_since_run: boolean | null;
    /** What the last attempt of a Job reported, from 0 to 100; null for none. */
    progress: number | null;
    /** Not told by an orchestrator older than these two. */
    depends_on?: string[];
    /** Those that keep it from starting now, each with why. */
    waiting_for?: { name: string; reason: string }[];
    /** What it is for, null when nobody wrote it. Not told by an older orchestrator. */
    description?: string | null;
}

interface AgentState {
    workload: string | null;
    revision: number | null;
    alive: boolean;
    lifecycle_state: string;
    started: boolean;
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
    /** Of the console: the package `pyorchestrate-web` runs from. */
    version: string;
    /** Null when the orchestrator will not tell it. */
    orchestrator_version: string | null;
    socket: string;
    can_scale: boolean;
    can_cancel: boolean;
    can_run: boolean;
    can_invoke: boolean;
    can_invoke_side_effects: boolean;
    read_only: string | null;
}

/** A value of the configuration, as the string it is or as the YAML of another. */
export type Setting = { string: string } | { text: string };

/** What a manifest writes of any workload: what a person wrote may have any shape. */
export interface SettingsView {
    agent?: unknown;
    config?: Record<string, Setting>;
    configRefs?: Record<string, { configMap?: unknown; key?: unknown }>;
    dependsOn?: unknown[];
    description?: unknown;
}

export interface DeploymentView extends SettingsView { replicas?: unknown }

/** Without `maxAttempts` it is 1, without `start` it is `auto`. */
export interface JobView extends SettingsView { maxAttempts?: unknown; start?: unknown }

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
    /** Those that a manifest manages: the ones only a program applied are not here. */
    jobs?: Record<string, JobView>;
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

/** A Job, also one that no manifest manages. */
export interface JobDefinition {
    name: string;
    /** What the preview says of the Job it found. */
    version: string;
    managed: boolean;
    view: JobView;
    code_only: CodeOnly[];
}

/** What tells the settings of a workload, of a Job also when no manifest manages it. */
export type SettingSource = Pick<ManifestState, 'view' | 'code_only'>;

/** With the classes it was read with: nothing else may run its own. */
export interface NamedJob extends JobDefinition { agents: Record<string, AgentClass> }

/** One difference between a manifest and what is running, as the server tells it. */
export interface ManifestChange {
    /** `orchestrator`, `configMap`, `deployment`, `service`, `route` or `job`. */
    kind: string;
    name: string;
    /** `create`, `update`, `delete`, or `rollout` when replicas are replaced. */
    action: string;
    detail: string;
}

/** A workload of an agent class; not `current` during a rollout to another class. */
export interface UsedBy {
    name: string;
    type: 'deployment' | 'job';
    current: boolean;
}

/** A method that the user wrote. */
export interface WrittenMethod {
    name: string;
    kind: 'method' | 'static' | 'class' | 'property';
    /** The parameters, without their defaults; null for a property. */
    signature: string | null;
    returns: string | null;
    doc: string | null;
    internal: boolean;
    /** The class that defines it, when it is not the one described. */
    defined_in: string | null;
    file: string;
    line: number;
}

/** A method of the template, in the order they run. */
export interface LifeCycleStep {
    name: string;
    summary: string;
    /** `forbidden`: the template runs the agent with it, and it is overridden. */
    status: 'written' | 'template' | 'forbidden';
    required: boolean;
    repeats: boolean;
    method: WrittenMethod | null;
}

/** The JSON Schema of an argument or a result: what PyOrchestrate writes of it. */
export interface Schema {
    type?: string;
    anyOf?: Schema[];
    enum?: (string | number | boolean)[];
    items?: Schema;
    properties?: Record<string, Schema>;
    required?: string[];
    additionalProperties?: Schema | false;
}

export interface DescribedCapability {
    method: WrittenMethod;
    description: string;
    side_effects: boolean;
    timeout: number;
    /** These two are missing from an orchestrator older than this console. */
    input_schema?: Schema;
    output_schema?: Schema;
    /** The expected errors it declares; missing too from an older one. */
    errors?: { reason: string; description: string | null }[];
}

/** A setting of the Config of an agent class. */
export interface ClassSetting {
    name: string;
    type: string | null;
    /** As JSON text, only for a plain value that the template gives. */
    default: string | null;
    /** The user wrote the default, which is not told. */
    set_in_code: boolean;
    origin: 'own' | 'template' | 'changed';
    declared_by: string;
}

export interface NamedType {
    name: string;
    type: string | null;
}

/** Something to correct, or to make better, in an agent class. */
export interface Check {
    level: 'mistake' | 'warning' | 'tip';
    code: string;
    title: string;
    text: string;
    file: string | null;
    line: number | null;
    /** The method that it is about, if it is about one that PyOrchestrate calls. */
    method: string | null;
}

interface ClassInUse {
    id: string;
    name: string;
    module: string;
    workloads: UsedBy[];
}

export interface DescribedClass extends ClassInUse {
    error: null;
    file: string | null;
    line: number | null;
    doc: string | null;
    template: string;
    runs_in: 'process' | 'thread';
    bases: string[];
    life_cycle: LifeCycleStep[];
    managed: string[];
    capabilities: DescribedCapability[];
    methods: WrittenMethod[];
    settings: ClassSetting[];
    attributes: NamedType[];
    plugins: NamedType[];
    checks: Check[];
}

export interface FailedClass extends ClassInUse {
    /** The kind of exception that describing it raised. */
    error: string;
}

export type ClassEntry = DescribedClass | FailedClass;

/** How the agent classes in use are made, and what connects them. */
export interface ClassesAnswer {
    instance: string;
    classes: ClassEntry[];
    services: { name: string; workload: string }[];
    routes: { address: string; service: string; capabilities: string[] }[];
}

/** What an agent wrote with its logger, or the orchestrator in its name. */
export interface LogLine {
    /** The order in which the lines were received. */
    seq: number;
    /** When it was written, on the clock of the agent. */
    t: number;
    level: string;
    level_no: number;
    /** `pool/child` for the child of a pool. */
    agent: string;
    workload: string | null;
    instance_id: string;
    generation: number;
    message: string;
    /** Where an exception came from. */
    trace: string | null;
    /** The message or the trace was longer than what is kept. */
    cut: boolean;
    /** Lines of the agent lost just before this one. */
    not_received: number;
    by_orchestrator: boolean;
}

/** The newest lines among those asked for. The counts leave out the level and the text. */
export interface LogsAnswer {
    lines: LogLine[];
    last_seq: number;
    count: number;
    skipped: number;
    not_received: number;
    errors: number;
    warnings: number;
    /** The lowest level that is collected. */
    level: string;
    instance: string;
    now: number;
}

/** A field of the state an agent reports. */
export interface ReportedField {
    name: string;
    schema: Schema;
    description: string | null;
}

/** What an attempt of a replica said last of its work. */
export interface ReportedReplica {
    workload: string;
    agent: string;
    attempt: number;
    /** The attempt is over: this is the last it said. */
    ended: boolean;
    /** When it said it, on the clock of the agent. */
    at: number;
    fields: ReportedField[];
    values: Record<string, string | number | boolean | null>;
}

/** What the agents said last of their work. One that said nothing is not here. */
export interface ReportedAnswer { replicas: ReportedReplica[] }

/** What the console reads of `GET /api/orchestrator/status`. */
export interface EngineStatus {
    run_mode?: string;
    /** `all`, or `custom` when only some commands are allowed. */
    allowed?: string;
    gateway?: string | null;
    min_ready_time?: number;
    agent_start_timeout?: number;
    agent_stop_timeout?: number;
    history_max_events?: number;
    history_max_calls?: number;
}

/** A call to a Service found in the code. What it chooses at run time is null. */
export interface WrittenCall {
    service: string | null;
    capability: string | null;
    file: string;
    line: number | null;
}

export interface CallerRef {
    kind: 'workload' | 'route' | 'client';
    name: string;
}

/** The calls that ended with an expected error, and the last of them. */
export interface ExpectedErrors { count: number; last: number; reason: string; message: string }

/** Those that failed. */
export interface FailedCalls { count: number; last: number; message: string }

export interface MadeCalls {
    from: CallerRef;
    service: string;
    workload: string;
    capability: string;
    count: number;
    last: number;
    running: number;
    expected: ExpectedErrors | null;
    failed: FailedCalls | null;
}

/** Calls that reached no replica. */
export interface RefusedCalls {
    from: CallerRef;
    service: string;
    count: number;
    last: number;
    code: number;
}

export interface ConnectedWorkload {
    name: string;
    type: 'deployment' | 'job';
    classes: string[];
    capabilities: string[];
    config_maps: string[];
    written_calls: WrittenCall[];
}

/** How the objects of the orchestrator are connected, and who called whom. */
export interface Connections {
    instance: string;
    now: number;
    /** The address of the command interface. */
    commands: string;
    gateway: { host: string; port: number } | null;
    clients: { name: string; last: number }[];
    routes: { address: string; service: string; capabilities: string[] }[];
    services: { name: string; workload: string }[];
    config_maps: string[];
    workloads: ConnectedWorkload[];
    calls: MadeCalls[];
    refused: RefusedCalls[];
}
