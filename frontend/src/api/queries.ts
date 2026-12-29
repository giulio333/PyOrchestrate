// The polling of the engine and the changes to it, as TanStack Query options.
import {
    focusManager, type QueryClient, queryOptions,
    useMutation, useQuery, useQueryClient,
} from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { ApiError, isOffline, request, setToken } from './client';
import { type CallsState, readCalls } from './calls';
import { type LogFilters, type LogsState, readLogs } from './logs';
import { type EngineState, readState } from './state';
import type {
    ClassesAnswer, ConsoleInfo, EngineStatus, HistoryEvent, JobDefinition, ManifestState, SettingSource,
    Workload,
} from './types';

const INTERVAL_MS = 1000;
const LONGEST_MS = 15_000;
const LOGS_INTERVAL_MS = 1000;
export const ENGINE_KEY = ['engine'] as const;
const LOGS_KEY = ['logs'] as const;
const CALLS_KEY = ['calls'] as const;

export function retryDelay(failures: number): number {
    return Math.min(INTERVAL_MS * 2 ** failures, LONGEST_MS);
}

type Optional = 'stats' | 'manifest' | 'connections' | 'reported';

/** What the one polling of a client has to remember between readings. */
interface Polling {
    failures: number;
    /** How many want each of what is read only when someone does. */
    callers: Record<Optional, number>;
    /** Until it resolves nothing is read. */
    held: Promise<void> | null;
    error: Error | null;
    /** Of the logs, which are read on their own. */
    logs: { failures: number; error: Error | null };
    /** Of the calls to the Services, the same. */
    calls: { failures: number; error: Error | null };
}

const pollings = new WeakMap<QueryClient, Polling>();

function pollingOf(client: QueryClient): Polling {
    let polling = pollings.get(client);
    if (!polling) {
        polling = {
            failures: 0, held: null, error: null,
            callers: { stats: 0, manifest: 0, connections: 0, reported: 0 },
            logs: { failures: 0, error: null }, calls: { failures: 0, error: null },
        };
        pollings.set(client, polling);
    }
    return polling;
}

function askFor(client: QueryClient, what: Optional): () => void {
    const { callers } = pollingOf(client);
    callers[what] += 1;
    return () => { callers[what] -= 1; };
}

/** The same, reading at once if it was not read. */
function askNowFor(client: QueryClient, what: 'manifest' | 'connections'): () => void {
    const stop = askFor(client, what);
    const { data } = client.getQueryState<EngineState>(ENGINE_KEY) ?? {};
    if (data?.[what] === null && !refusesToken(pollingOf(client).error)) readAgain(client);
    return stop;
}

/** Have the statistics read until the returned function is called. */
export const askForStats = (client: QueryClient) => askFor(client, 'stats');

/** Have what the agents report read until the returned function is called. */
export const askForReported = (client: QueryClient) => askFor(client, 'reported');

/** Have the manifest read, at once if it was not, until the returned function is called. */
export const askForManifest = (client: QueryClient) => askNowFor(client, 'manifest');

/** Have the connections read, at once if they were not, until the returned function is called. */
export const askForConnections = (client: QueryClient) => askNowFor(client, 'connections');

/**
 * Read nothing until the returned function is called, then read at once. The
 * orchestrator carries out one command at a time: during a long one a reading would
 * get no answer, and the pages would say that nothing answers.
 */
export function holdReadings(client: QueryClient): () => void {
    const polling = pollingOf(client);
    let release = () => {};
    polling.held = new Promise(resolve => { release = resolve; });
    void client.cancelQueries({ queryKey: ENGINE_KEY });
    void client.cancelQueries({ queryKey: LOGS_KEY });
    void client.cancelQueries({ queryKey: CALLS_KEY });
    return () => {
        polling.held = null;
        release();
        if (!refusesToken(polling.error)) readAgain(client);
    };
}

async function read(client: QueryClient, signal: AbortSignal): Promise<EngineState> {
    const polling = pollingOf(client);
    await polling.held;
    signal.throwIfAborted();
    const previous = client.getQueryData<EngineState>(ENGINE_KEY) ?? null;
    try {
        const { stats, manifest, connections, reported } = polling.callers;
        const state = await readState(previous, {
            stats: stats > 0, manifest: manifest > 0, connections: connections > 0,
            reported: reported > 0,
        }, signal);
        const failed = polling.failures > 0;
        Object.assign(polling, { failures: 0, error: null });
        // The server may have been started again, allowing other things.
        if (failed) {
            askConsoleAgain(client);
            askLogsAgain(client);
        }
        return state;
    } catch (error) {
        // A reading given up for a newer one has not failed.
        if (!signal.aborted) {
            polling.failures += 1;
            polling.error = error as Error;
        }
        throw error;
    }
}

const refusesToken = (error: Error | null) =>
    error instanceof ApiError && error.kind === 'locked';

// A wrong token must not be sent again until someone changes it.
function isLocked(query: { state: { error: Error | null } }): boolean {
    return refusesToken(query.state.error);
}

/** The console is also locked when the engine has been told so. */
const consoleLocked = (client: QueryClient, query: { state: { error: Error | null } }) =>
    isLocked(query) || refusesToken(pollingOf(client).error);

/** What is allowed may have changed: ask, unless the token is refused. */
function askConsoleAgain(client: QueryClient): void {
    void client.invalidateQueries(
        { queryKey: ['console'], predicate: query => !consoleLocked(client, query) });
}

/** They wait longer and longer without an answer, and now there is one. */
function askLogsAgain(client: QueryClient): void {
    const { logs } = pollingOf(client);
    if (refusesToken(logs.error)) return;
    logs.failures = 0;
    void client.invalidateQueries({ queryKey: LOGS_KEY });
}

export function engineQuery(client: QueryClient) {
    return queryOptions({
        queryKey: ENGINE_KEY,
        queryFn: ({ signal }) => read(client, signal),
        // Also holds the reading of a tab opened in the background.
        enabled: () => focusManager.isFocused(),
        retry: false,
        // The server is on localhost: no network is no reason to pause.
        networkMode: 'always',
        // Comparing thousands of events every second would be waste.
        structuralSharing: false,
        staleTime: 0,
        refetchInterval: query =>
            !isLocked(query) && retryDelay(pollingOf(client).failures),
        refetchIntervalInBackground: false,
        refetchOnWindowFocus: query => !isLocked(query) && 'always',
        // Mounting reads only what was never read: the interval does the rest.
        refetchOnMount: false,
        retryOnMount: false,
        refetchOnReconnect: false,
    });
}

/** The error to show: a first reading tried again keeps the one before. */
export function engineError(
    client: QueryClient,
    { data, error }: { data: unknown; error: Error | null },
): Error | null {
    return error ?? (data === undefined ? pollingOf(client).error : null);
}

/** Use another token, and read with it everything the old one was used for. */
export function changeToken(client: QueryClient, token: string | null): void {
    setToken(token);
    Object.assign(pollingOf(client), {
        failures: 0, error: null,
        logs: { failures: 0, error: null }, calls: { failures: 0, error: null },
    });
    void client.resetQueries();
}

/** The one polling of the engine, however many components call this. */
export function useEngine(
    { stats = false, manifest = false, connections = false, reported = false }:
    { stats?: boolean; manifest?: boolean; connections?: boolean; reported?: boolean } = {},
) {
    const client = useQueryClient();
    // Declared before the query, so the first reading already knows.
    useEffect(() => (stats ? askForStats(client) : undefined), [client, stats]);
    // Before those that read at once, which then read this too.
    useEffect(() => (reported ? askForReported(client) : undefined), [client, reported]);
    useEffect(() => (manifest ? askForManifest(client) : undefined), [client, manifest]);
    useEffect(
        () => (connections ? askForConnections(client) : undefined), [client, connections]);
    const { data, error, dataUpdatedAt } = useQuery(engineQuery(client));
    return { data, dataUpdatedAt, error: engineError(client, { data, error }) };
}

export function consoleQuery(client: QueryClient, instance: string | undefined) {
    return queryOptions({
        // Another orchestrator may allow other commands.
        queryKey: ['console', instance],
        queryFn: ({ signal }) => request<ConsoleInfo>('/api/console', undefined, signal),
        enabled: instance !== undefined,
        retry: false,
        networkMode: 'always',
        staleTime: Infinity,
        refetchOnWindowFocus: query => !consoleLocked(client, query) && 'always',
        refetchOnMount: false,
        retryOnMount: false,
        // The count never restarts, but the first success ends these retries.
        refetchInterval: query => query.state.status === 'error'
            && !consoleLocked(client, query) && retryDelay(query.state.errorUpdateCount - 1),
    });
}

export function useConsoleInfo() {
    const client = useQueryClient();
    const { data } = useQuery({ ...engineQuery(client), select: state => state.instance });
    return useQuery(consoleQuery(client, data));
}

/** For what changes seldom: read when a page that shows it is opened. */
const ON_OPENING = {
    retry: false,
    networkMode: 'always',
    staleTime: Infinity,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    // A refusal is an answer; only no answer is asked again.
    refetchInterval: ({ state }: { state: { error: Error | null; errorUpdateCount: number } }) =>
        isOffline(state.error) && retryDelay(state.errorUpdateCount - 1),
} as const;

/**
 * The settings of a workload, read once for each version of a workload and again when its
 * page is opened: ConfigMaps have versions of their own.
 */
export function settingsQuery(
    instance: string,
    { name, workload_type, spec_version }: Pick<Workload, 'name' | 'workload_type' | 'spec_version'>,
) {
    return queryOptions({
        queryKey: ['settings', instance, workload_type, name, spec_version],
        queryFn: ({ signal }): Promise<SettingSource> => (workload_type === 'job'
            ? readJob(name, signal)
            : request<ManifestState>('/api/manifest', undefined, signal)),
        ...ON_OPENING,
    });
}

/** The manifest leaves out the Jobs that only a program applied: each is asked for by name. */
async function readJob(name: string, signal: AbortSignal) {
    const { view, job } = await request<ManifestState & { job: JobDefinition }>(
        `/api/manifest?job=${encodeURIComponent(name)}`, undefined, signal);
    return { view: { ...view, jobs: { [name]: job.view } }, code_only: job.code_only };
}

/** What the classes in use depend on, of what the engine is asked every second. */
const classesOf = (workloads: Workload[]) => JSON.stringify(workloads.map(item => [
    item.name, item.workload_id, item.spec_version,
    // The end of a rollout changes nothing else.
    item.instance_revisions.map(({ revision }) => revision),
]));

/**
 * The agent classes, read once for each set of workloads and again when a page that
 * shows them is opened: Services and Routes have no part in that set.
 */
export function classesQuery(instance: string, workloads: Workload[]) {
    return queryOptions({
        queryKey: ['classes', instance, classesOf(workloads)],
        queryFn: ({ signal }) => request<ClassesAnswer>('/api/agent-classes', undefined, signal),
        ...ON_OPENING,
    });
}

/**
 * The agent classes in use. Those of before stay while the ones of other workloads
 * are read, or get no answer: a component is to be of one orchestrator only.
 */
export function useClasses(
    { instance, workloads }: EngineState,
): { data?: ClassesAnswer; error: Error | null } {
    const { data, error } = useQuery(classesQuery(instance, workloads));
    const [last, setLast] = useState(data);
    if (data && data !== last) setLast(data);
    return { data: !error || isOffline(error) ? data ?? last : undefined, error };
}

/** The settings of the orchestrator, undefined until read and where it tells none. */
export function useStatus(instance: string): EngineStatus | undefined {
    const { data, error } = useQuery({
        queryKey: ['status', instance],
        queryFn: ({ signal }) =>
            request<EngineStatus>('/api/orchestrator/status', undefined, signal),
        ...ON_OPENING,
    });
    return !error || isOffline(error) ? data : undefined;
}

async function readLines(
    client: QueryClient, filters: LogFilters, signal: AbortSignal,
): Promise<LogsState> {
    const polling = pollingOf(client);
    await polling.held;
    signal.throwIfAborted();
    const previous = client.getQueryData<LogsState>([...LOGS_KEY, filters]) ?? null;
    try {
        const state = await readLogs(previous, filters, signal);
        polling.logs = { failures: 0, error: null };
        return state;
    } catch (error) {
        // A reading given up for another one has not failed.
        if (!signal.aborted) {
            polling.logs = { failures: polling.logs.failures + 1, error: error as Error };
        }
        throw error;
    }
}

/** What the agents write, read only while a page shows it. */
export function logsQuery(client: QueryClient, filters: LogFilters) {
    const locked = () => {
        const { error, logs } = pollingOf(client);
        return refusesToken(error) || refusesToken(logs.error);
    };
    const delay = () => {
        const { failures } = pollingOf(client).logs;
        return failures ? retryDelay(failures) : LOGS_INTERVAL_MS;
    };
    return queryOptions({
        queryKey: [...LOGS_KEY, filters],
        queryFn: ({ signal }) => readLines(client, filters, signal),
        enabled: () => focusManager.isFocused(),
        retry: false,
        networkMode: 'always',
        structuralSharing: false,
        staleTime: 0,
        // Read again later, what came meanwhile would look like a hole.
        gcTime: 0,
        refetchInterval: () => !locked() && delay(),
        refetchIntervalInBackground: false,
        refetchOnWindowFocus: () => !locked() && 'always',
        refetchOnReconnect: false,
    });
}

async function readTheCalls(
    client: QueryClient, instance: string, signal: AbortSignal,
): Promise<CallsState> {
    const polling = pollingOf(client);
    await polling.held;
    signal.throwIfAborted();
    const previous = client.getQueryData<CallsState>([...CALLS_KEY, instance]) ?? null;
    try {
        const state = await readCalls(previous, signal);
        polling.calls = { failures: 0, error: null };
        return state;
    } catch (error) {
        if (!signal.aborted) {
            polling.calls = { failures: polling.calls.failures + 1, error: error as Error };
        }
        throw error;
    }
}

/** The calls to the Services, read only while a page shows them. */
export function callsQuery(client: QueryClient, instance: string) {
    const locked = () => {
        const { error, calls } = pollingOf(client);
        return refusesToken(error) || refusesToken(calls.error);
    };
    return queryOptions({
        queryKey: [...CALLS_KEY, instance],
        queryFn: ({ signal }) => readTheCalls(client, instance, signal),
        enabled: () => focusManager.isFocused(),
        retry: false,
        networkMode: 'always',
        structuralSharing: false,
        staleTime: 0,
        refetchInterval: () => !locked() && retryDelay(pollingOf(client).calls.failures),
        refetchIntervalInBackground: false,
        refetchOnWindowFocus: () => !locked() && 'always',
        refetchOnReconnect: false,
    });
}

export interface Calls {
    /** Undefined until they are read. */
    events?: HistoryEvent[];
    /** Why they could not be read, while there are none to show. */
    failure: string | null;
}

/** null while nobody `wants` them. */
export function useCalls(instance: string, wants: boolean): Calls | null {
    const client = useQueryClient();
    const query = callsQuery(client, instance);
    const { data } = useQuery({ ...query, enabled: wants && query.enabled });
    if (!wants) return null;
    // As for the logs: a reading tried again keeps the reason of the one before.
    const { error } = pollingOf(client).calls;
    return { events: data?.events, failure: data ? null : error && error.message };
}

/** Why the logs cannot be read: without any, asking again does not take the reason off. */
export function logsError(
    client: QueryClient, { data, error }: { data: unknown; error: Error | null },
): Error | null {
    return error ?? (data === undefined ? pollingOf(client).logs.error : null);
}

/** The orchestrator, or its version, gives no logs: what was read before is no use. */
const givesNoLogs = (error: Error | null): error is ApiError =>
    error instanceof ApiError && (error.kind === 'refused' || error.status === 501);

export interface Logs {
    /** Those of the filters before stay, with their filters, until there are others. */
    data?: LogsState;
    /** Why there are none to show. */
    refusal: string | null;
    /** Why the last reading failed, while the one before is still shown. */
    failure: string | null;
}

export function useLogs(filters: LogFilters): Logs {
    const client = useQueryClient();
    const result = useQuery(logsQuery(client, filters));
    const { data } = result;
    const error = logsError(client, result);
    const [last, setLast] = useState(data);
    if (data && data !== last) setLast(data);
    if (givesNoLogs(error)) return { refusal: error.message, failure: null };
    return { data: data ?? last, refusal: null, failure: error && error.message };
}

// A reading in flight may predate the change: it is aborted, not joined.
function readAgain(client: QueryClient): void {
    void client.cancelQueries({ queryKey: ENGINE_KEY })
        .then(() => client.invalidateQueries({ queryKey: ENGINE_KEY }));
}

/** Whether the token is known to be refused: nothing is to be sent with it. */
export const isRefusedToken = (client: QueryClient) => refusesToken(pollingOf(client).error);

/** A change found the token refused: nothing more is sent with it. */
export function lock(client: QueryClient, error: Error): void {
    pollingOf(client).error = error;
    const engine = client.getQueryCache().find({ queryKey: ENGINE_KEY });
    void client.cancelQueries({ queryKey: ENGINE_KEY })
        .then(() => engine?.setState({ status: 'error', error, fetchStatus: 'idle' }));
}

function changeOptions<V>(client: QueryClient, send: (variables: V) => Promise<Workload>) {
    return {
        mutationFn: send,
        networkMode: 'always' as const,
        onError: (error: Error) => {
            if (refusesToken(error)) lock(client, error);
            if (error instanceof ApiError && error.kind === 'refused') askConsoleAgain(client);
        },
        onSettled: (_: unknown, error: Error | null) => {
            if (!refusesToken(error)) readAgain(client);
        },
    };
}

const pathOf = (name: string) => `/api/workloads/${encodeURIComponent(name)}`;

export function scaleMutation(client: QueryClient) {
    return changeOptions(client, ({ name, replicas }: { name: string; replicas: number }) =>
        request<Workload>(`${pathOf(name)}/scale`, { replicas }));
}

export function cancelMutation(client: QueryClient) {
    return changeOptions(client, (name: string) =>
        request<Workload>(`${pathOf(name)}/cancel`, {}));
}

export function runMutation(client: QueryClient) {
    return changeOptions(client, (name: string) =>
        request<Workload>(`${pathOf(name)}/run`, {}));
}

export function useScale() {
    return useMutation(scaleMutation(useQueryClient()));
}

export function useCancel() {
    return useMutation(cancelMutation(useQueryClient()));
}

export function useRunJob() {
    return useMutation(runMutation(useQueryClient()));
}
