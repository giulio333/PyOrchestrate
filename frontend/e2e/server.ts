// A real orchestrator and a real pyorchestrate-web for each test.
import { type ChildProcess, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test as base } from '@playwright/test';

const E2E = fileURLToPath(new URL('.', import.meta.url));
const ROOT = resolve(E2E, '../..');
const PYTHON = interpreter(process.env.PYTHON ?? resolve(ROOT, '.venv/bin/python'));

export interface Console {
    url: string;
    engine: { address: string };
    stopEngine: () => Promise<void>;
    startEngine: () => Promise<void>;
}

export interface ConsoleOptions {
    /** More arguments of pyorchestrate-web, such as --allow-control. */
    server?: string[];
    /** Workloads of engine.py that only some tests need. */
    extras?: string[];
}

interface Started {
    child: ChildProcess;
    errors: () => string;
}

interface Workload {
    name: string;
    ready: number;
    result: string | null;
}

// A bare name is looked up in PATH; a path counts from where npm was run.
function interpreter(value: string): string {
    return value.includes('/') ? resolve(value) : value;
}

async function freePort(): Promise<number> {
    const server = createServer().listen(0, '127.0.0.1');
    await once(server, 'listening');
    const address = server.address();
    server.close();
    if (address === null || typeof address === 'string') throw new Error('no port');
    return address.port;
}

function start(args: string[], folder: string): Started {
    const child = spawn(PYTHON, args, {
        cwd: folder,
        env: { ...process.env, PYTHONPATH: ROOT },
        stdio: ['pipe', 'ignore', 'pipe'],
        // A group of its own, so agents in processes can be killed with it.
        detached: true,
    });
    let errors = '';
    child.stderr?.on('data', chunk => { errors = (errors + String(chunk)).slice(-4000); });
    child.on('error', error => { errors += String(error); });
    return { child, errors: () => errors };
}

/** Ask a process to end, then kill whatever is left of its group. */
async function stop({ child }: Started, ask: () => void): Promise<void> {
    const { pid } = child;
    if (pid === undefined) return;
    if (child.exitCode === null && child.signalCode === null) {
        const exited = once(child, 'exit');
        ask();
        const late = setTimeout(() => child.kill('SIGKILL'), 15_000);
        await exited;
        clearTimeout(late);
    }
    try {
        process.kill(-pid, 'SIGKILL');
    } catch {
        // Nothing is left, as expected.
    }
}

const stopEngine = (engine: Started) => stop(engine, () => engine.child.stdin?.end());
const stopServer = (server: Started) => stop(server, () => server.child.kill('SIGTERM'));

function authorization(args: string[]): Record<string, string> {
    const at = args.indexOf('--auth-token');
    return at < 0 ? {} : { Authorization: `Bearer ${args[at + 1]}` };
}

async function workloads(url: string, args: string[]): Promise<Workload[]> {
    const response = await fetch(`${url}/api/workloads`, {
        headers: { Accept: 'application/json', ...authorization(args) },
    });
    const body = (await response.json()) as { data?: { workloads: Workload[] } };
    return body.data?.workloads ?? [];
}

/** Wait until the workloads of the mockup are as the tests expect them. */
async function ready(url: string, args: string[], processes: Started[]): Promise<void> {
    const state = async () => {
        const found = await workloads(url, args).catch(() => []);
        const of = (name: string) => found.find(item => item.name === name);
        return {
            collector: of('collector')?.ready,
            publisher: of('publisher')?.ready,
            report: of('nightly-report')?.result,
            cleanup: of('cleanup')?.result,
        };
    };
    const expected = { collector: 3, publisher: 1, report: 'succeeded', cleanup: 'failed' };
    try {
        await expect.poll(state, { timeout: 20_000 }).toEqual(expected);
    } catch (error) {
        throw new Error(`${error}\n${processes.map(item => item.errors()).join('\n')}`);
    }
}

export const test = base.extend<{ options: ConsoleOptions; console: Console }>({
    options: [{}, { option: true }],
    console: async ({ options }, use) => {
        const args = options.server ?? [];
        const extras = (options.extras ?? []).flatMap(name => ['--extra', name]);
        const folder = await mkdtemp(join(tmpdir(), 'console-'));
        const [port, zmq] = [await freePort(), await freePort()];
        const address = `tcp://127.0.0.1:${zmq}`;
        const url = `http://127.0.0.1:${port}`;
        const startEngine = () =>
            start([join(E2E, 'engine.py'), String(zmq), ...extras], folder);
        const server = start(['-m', 'PyOrchestrate.web_interface.server',
            '--port', String(port), '--socket', address, ...args], folder);
        let engine = startEngine();
        try {
            await ready(url, args, [engine, server]);
            await use({
                url,
                engine: { address },
                stopEngine: () => stopEngine(engine),
                startEngine: async () => {
                    await stopEngine(engine);
                    engine = startEngine();
                    await ready(url, args, [engine, server]);
                },
            });
        } finally {
            await Promise.all([stopEngine(engine), stopServer(server)]);
            await rm(folder, { recursive: true, force: true });
        }
    },
});

export { expect };
