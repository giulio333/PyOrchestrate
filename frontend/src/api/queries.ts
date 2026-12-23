// The polling of the engine and the changes to it, as TanStack Query options.
import {
    focusManager, keepPreviousData, type QueryClient, queryOptions,
    useMutation, useQuery, useQueryClient,
} from '@tanstack/react-query';
import { useEffect } from 'react';
import { ApiError, request, setToken } from './client';
import { type EngineState, readState } from './state';
import type { ConsoleInfo, ManifestState, Workload } from './types';

const INTERVAL_MS = 2000;
const LONGEST_MS = 15_000;
export const ENGINE_KEY = ['engine'] as const;

export function retryDelay(failures: number): number {
    return Math.min(INTERVAL_MS * 2 ** failures, LONGEST_MS);
}

/** What the one polling of a client has to remember between readings. */
interface Polling {
    failures: number;
    statsCallers: number;
    error: Error | null;
}

const pollings = new WeakMap<QueryClient, Polling>();

function pollingOf(client: QueryClient): Polling {
    let polling = pollings.get(client);
    if (!polling) {
        polling = { failures: 0, statsCallers: 0, error: null };
        pollings.set(client, polling);
    }
    return polling;
}

/** Have the statistics read until the returned function is called. */
export function askForStats(client: QueryClient): () => void {
    const polling = pollingOf(client);
    polling.statsCallers += 1;
    return () => { polling.statsCallers -= 1; };
}

async function read(client: QueryClient, signal: AbortSignal): Promise<EngineState> {
    const polling = pollingOf(client);
    const previous = client.getQueryData<EngineState>(ENGINE_KEY) ?? null;
    try {
        const stats = polling.statsCallers > 0;
        const state = await readState(previous, { stats }, signal);
        Object.assign(polling, { failures: 0, error: null });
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

// A wrong token must not be sent again until someone changes it.
function isLocked(query: { state: { error: Error | null } }): boolean {
    return query.state.error instanceof ApiError && query.state.error.kind === 'locked';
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
        // Comparing thousands of events every 2 s would be waste.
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
    Object.assign(pollingOf(client), { failures: 0, error: null });
    void client.resetQueries();
}

/** The one polling of the engine, however many components call this. */
export function useEngine({ stats = false }: { stats?: boolean } = {}) {
    const client = useQueryClient();
    // Declared before the query, so the first reading already knows.
    useEffect(() => (stats ? askForStats(client) : undefined), [client, stats]);
    const { data, error, dataUpdatedAt } = useQuery(engineQuery(client));
    return { data, dataUpdatedAt, error: engineError(client, { data, error }) };
}

export function consoleQuery(instance: string | undefined) {
    return queryOptions({
        // Another orchestrator may allow other commands.
        queryKey: ['console', instance],
        queryFn: ({ signal }) => request<ConsoleInfo>('/api/console', undefined, signal),
        enabled: instance !== undefined,
        retry: false,
        networkMode: 'always',
        staleTime: Infinity,
        refetchOnWindowFocus: query => !isLocked(query),
        refetchOnMount: false,
        retryOnMount: false,
        // The count never restarts, but the first success ends these retries.
        refetchInterval: query => query.state.status === 'error' && !isLocked(query)
            && retryDelay(query.state.errorUpdateCount - 1),
    });
}

export function useConsoleInfo() {
    const client = useQueryClient();
    const { data } = useQuery({ ...engineQuery(client), select: state => state.instance });
    return useQuery(consoleQuery(data));
}

/**
 * The configuration, read once for each version of a workload and again when its
 * page is opened: ConfigMaps have versions of their own.
 */
export function manifestQuery(instance: string, name: string, version: number) {
    return queryOptions({
        queryKey: ['manifest', instance, name, version],
        queryFn: ({ signal }) => request<ManifestState>('/api/manifest', undefined, signal),
        retry: false,
        networkMode: 'always',
        staleTime: Infinity,
        refetchOnMount: 'always',
        refetchOnWindowFocus: false,
        // What was shown stays while the next version is read.
        placeholderData: keepPreviousData,
        // A refusal is an answer; only no answer is asked again.
        refetchInterval: query => isOffline(query.state.error)
            && retryDelay(query.state.errorUpdateCount - 1),
    });
}

const isOffline = (error: Error | null) =>
    error instanceof ApiError && error.kind === 'offline';

// A reading in flight may predate the change: it is aborted, not joined.
function readAgain(client: QueryClient): void {
    void client.cancelQueries({ queryKey: ENGINE_KEY })
        .then(() => client.invalidateQueries({ queryKey: ENGINE_KEY }));
}

function changeOptions<V>(client: QueryClient, send: (variables: V) => Promise<Workload>) {
    return {
        mutationFn: send,
        networkMode: 'always' as const,
        onSettled: () => readAgain(client),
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

export function useScale() {
    return useMutation(scaleMutation(useQueryClient()));
}

export function useCancel() {
    return useMutation(cancelMutation(useQueryClient()));
}
