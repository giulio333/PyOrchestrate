// One way to ask pyorchestrate-web, and one kind of error whatever it answers.

const TIMEOUT_MS = 10_000;

export class ApiError extends Error {
    readonly kind: 'offline' | 'locked' | 'refused' | 'failed';
    /** The code of the answer, 0 without one. */
    readonly status: number;
    /** The code of an expected error of a capability, null for any other. */
    readonly reason: string | null;
    /** What that error tells besides its message. */
    readonly data: unknown;

    constructor(
        kind: ApiError['kind'], status: number, message: string,
        reason: string | null = null, data: unknown = null,
    ) {
        super(message);
        this.name = 'ApiError';
        this.kind = kind;
        this.status = status;
        this.reason = reason;
        this.data = data;
    }
}

/** Nobody answered, which is no answer about what was asked. */
export const isOffline = (error: Error | null) =>
    error instanceof ApiError && error.kind === 'offline';

// Never stored: a reload asks for it again.
let token: string | null = null;

export function setToken(value: string | null): void {
    token = value;
}

interface Body {
    status?: unknown;
    data?: unknown;
    error?: unknown;
    code?: unknown;
    detail?: unknown;
    reason?: unknown;
}

function parse(text: string): Body | null {
    try {
        const value: unknown = JSON.parse(text);
        return typeof value === 'object' ? value : null;
    } catch {
        return null;
    }
}

/** FastAPI describes invalid input with a list, everything else with a text. */
function messageOf(body: Body | null, status: number): string {
    if (typeof body?.error === 'string') return body.error;
    if (typeof body?.detail === 'string') return body.detail;
    if (Array.isArray(body?.detail)) {
        const found = body.detail as { loc: unknown[]; msg: string }[];
        return found.map(item => `${item.loc.join('.')}: ${item.msg}`).join('; ');
    }
    return `HTTP ${status}`;
}

function kindOf(status: number, message: string): ApiError['kind'] {
    if (status === 503 || status === 504) return 'offline';
    if (status === 401 || (status === 403 && message === 'Not authenticated')) return 'locked';
    return status >= 400 && status < 500 ? 'refused' : 'failed';
}

/** The data of an answer, without the envelope of the orchestrator's commands. */
function dataOf(response: Response, text: string): unknown {
    const body = parse(text);
    if (response.ok && body !== null && body.status !== 'error') {
        return body.status === 'success' && 'data' in body ? body.data : body;
    }
    const status = typeof body?.code === 'number' && body.code ? body.code : response.status;
    const message = messageOf(body, status);
    const reason = typeof body?.reason === 'string' ? body.reason : null;
    throw new ApiError(
        kindOf(status, message), status, message, reason, reason && body?.data);
}

// fetch would refuse such a token too, but as it does when there is no network.
function headersOf(): Headers {
    const headers = new Headers({ Accept: 'application/json' });
    if (token === null) return headers;
    try {
        headers.set('Authorization', `Bearer ${token}`);
    } catch {
        throw new ApiError('locked', 0, 'The token has a character that cannot be sent');
    }
    return headers;
}

function options(headers: Headers, body: unknown, signal: AbortSignal): RequestInit {
    if (body === undefined) return { method: 'GET', headers, signal };
    headers.set('Content-Type', 'application/json');
    return { method: 'POST', headers, signal, body: JSON.stringify(body) };
}

/**
 * GET a path, or POST a body to it.
 *
 * An abort of `signal` is thrown on as it is; no answer within `patience`, in
 * milliseconds, is `offline`.
 */
export async function request<T>(
    path: string, body?: unknown, signal?: AbortSignal, patience = TIMEOUT_MS,
): Promise<T> {
    const headers = headersOf();
    const limit = new AbortController();
    const timer = setTimeout(() => limit.abort(), patience);
    const stop = signal ? AbortSignal.any([signal, limit.signal]) : limit.signal;
    let response: Response;
    let text: string;
    try {
        response = await fetch(path, options(headers, body, stop));
        text = await response.text();
    } catch (error) {
        if (signal?.aborted) throw error;
        throw new ApiError('offline', 0, 'No answer from the server');
    } finally {
        clearTimeout(timer);
    }
    return dataOf(response, text) as T;
}
