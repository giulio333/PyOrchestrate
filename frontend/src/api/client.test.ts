import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError, request, setToken } from './client';
import { type Fake, fakeFetch, type Reply } from './fake';
import consoleInfo from './fixtures/console.json';
import controlDisabled from './fixtures/error-control-disabled.json';
import noOrchestrator from './fixtures/error-no-orchestrator.json';
import noToken from './fixtures/error-no-token.json';
import unknownAgent from './fixtures/error-unknown-agent.json';
import unknownWorkload from './fixtures/error-unknown-workload.json';
import invalid from './fixtures/error-validation.json';
import wrongToken from './fixtures/error-wrong-token.json';
import workloads from './fixtures/workloads.json';

let fake: Fake;

beforeEach(() => { fake = fakeFetch(); });
afterEach(() => {
    setToken(null);
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

async function failure(reply: Reply | 'down'): Promise<ApiError> {
    fake.every = reply;
    const error = await request('/api/workloads').catch((found: unknown) => found);
    expect(error).toBeInstanceOf(ApiError);
    return error as ApiError;
}

const envelope = (status: number, code: number, error: string): Reply =>
    ({ status, body: { status: 'error', error, code, data: {} } });

const errorCases: [string, Reply | 'down', ApiError['kind'], number, string][] = [
    ['an envelope with HTTP 200', unknownAgent, 'refused', 404, 'Agent nothing not found'],
    ['an envelope with its code', unknownWorkload, 'refused', 404, "Unknown workload 'nothing'"],
    ['a command not allowed', envelope(200, 403, "Command 'ps' is not allowed."), 'refused', 403, "Command 'ps' is not allowed."],
    ['an envelope that failed', envelope(200, 500, 'boom'), 'failed', 500, 'boom'],
    ['a missing token', noToken, 'locked', 401, 'Not authenticated'],
    ['a wrong token', wrongToken, 'locked', 401, 'Invalid authentication token'],
    ['an older FastAPI without a token', { status: 403, body: { detail: 'Not authenticated' } }, 'locked', 403, 'Not authenticated'],
    ['a change without --allow-control', controlDisabled, 'refused', 403, 'Workload control is disabled'],
    ['a list of validation errors', invalid, 'refused', 422, 'query.last: Input should be a valid integer, unable to parse string as an integer'],
    ['a missing orchestrator', noOrchestrator, 'offline', 503, noOrchestrator.body.detail],
    ['a late apply', { status: 504, body: { detail: 'No answer' } }, 'offline', 504, 'No answer'],
    ['a server that crashed', { status: 500, body: 'Internal Server Error' }, 'failed', 500, 'HTTP 500'],
    ['a page instead of JSON', { status: 200, body: '<html>' }, 'failed', 200, 'HTTP 200'],
    ['no network', 'down', 'offline', 0, 'No answer from the server'],
];

test.each(errorCases)('%s is %s', async (_, reply, kind, status, message) => {
    const error = await failure(reply);
    expect({ kind: error.kind, status: error.status, message: error.message })
        .toEqual({ kind, status, message });
});

test('an expected error of a capability has its code and its data', async () => {
    const error = await failure({
        status: 422,
        body: { detail: 'Only 2 left', reason: 'out_of_stock', data: { left: 2 } },
    });
    expect(error).toMatchObject({
        message: 'Only 2 left', status: 422, reason: 'out_of_stock', data: { left: 2 },
    });
    expect((await failure(invalid)).reason).toBeNull();
});

describe('a request', () => {
    test('gives the data of an envelope', async () => {
        await expect(request('/api/workloads')).resolves.toEqual(workloads.body.data);
    });

    test('gives an answer without envelope as it is', async () => {
        fake.every = consoleInfo;
        await expect(request('/api/console')).resolves.toEqual(consoleInfo.body);
    });

    test('is a POST when there is a body', async () => {
        await request('/api/workloads');
        await request('/api/workloads', {});
        const [get, post] = fake.calls.map(call => call.init);
        expect(get).toMatchObject({ method: 'GET' });
        expect(get?.body).toBeUndefined();
        expect(post).toMatchObject({ method: 'POST', body: '{}' });
        expect(new Headers(post?.headers).get('Content-Type')).toBe('application/json');
    });

    test('is given up as offline after 10 s', async () => {
        vi.useFakeTimers();
        fake.every = 'hang';
        const found = request('/api/workloads').catch((error: unknown) => error);
        await vi.advanceTimersByTimeAsync(9999);
        expect(fake.calls[0]?.init.signal?.aborted).toBe(false);
        await vi.advanceTimersByTimeAsync(1);
        expect(await found).toMatchObject({ kind: 'offline', status: 0 });
    });

    test('can be given longer, for an apply', async () => {
        vi.useFakeTimers();
        fake.every = 'hang';
        const found = request('/api/manifest/apply', {}, undefined, 40_000)
            .catch((error: unknown) => error);
        await vi.advanceTimersByTimeAsync(39_999);
        expect(fake.calls[0]?.init.signal?.aborted).toBe(false);
        await vi.advanceTimersByTimeAsync(1);
        expect(await found).toMatchObject({ kind: 'offline', status: 0 });
    });

    test('cancelled by the caller is not a failure of the server', async () => {
        fake.every = 'hang';
        const cancel = new AbortController();
        const found = request('/api/workloads', undefined, cancel.signal)
            .catch((error: unknown) => error);
        cancel.abort();
        const error = await found;
        expect(error).not.toBeInstanceOf(ApiError);
        expect(error).toMatchObject({ name: 'AbortError' });
    });
});

test('the token is only in memory', async () => {
    const stored = vi.fn();
    const storage = { setItem: stored, getItem: () => null };
    const page = { set cookie(value: string) { stored(value); } };
    vi.stubGlobal('localStorage', storage);
    vi.stubGlobal('sessionStorage', storage);
    vi.stubGlobal('document', page);
    setToken('secret');
    await request('/api/workloads');
    setToken(null);
    await request('/api/workloads');
    const sent = fake.calls.map(call => new Headers(call.init.headers).get('Authorization'));
    expect(sent).toEqual(['Bearer secret', null]);
    expect(fake.paths().join()).not.toContain('secret');
    expect(stored).not.toHaveBeenCalled();
});

test.each(['abc\u2019', 'two\nlines'])('a token no header can hold is locked (%j)', async token => {
    setToken(token);
    const error = await request('/api/workloads').catch((found: unknown) => found);
    expect(error).toMatchObject({
        kind: 'locked', status: 0,
        message: 'The token has a character that cannot be sent',
    });
    expect(fake.calls).toHaveLength(0);
});
