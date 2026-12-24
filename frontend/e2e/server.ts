// A real orchestrator and a real pyorchestrate-web for each test.
import { type ChildProcess, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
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
    /** A command of engine.py, such as `remove publisher`. */
    tell: (command: string) => void;
    stopEngine: () => Promise<void>;
    startEngine: () => Promise<void>;
    /** pyorchestrate-web again, on the same port, with these arguments. */
    restartServer: (args: string[]) => Promise<void>;
}

export interface ConsoleOptions {
    /** More arguments of pyorchestrate-web, such as --allow-control. */
    server?: string[];
    /** Workloads of engine.py that only some tests need. */
    extras?: string[];
    /** An orchestrator without workloads. */
    empty?: boolean;
    historyMaxEvents?: number;
    /** allowed_commands of the orchestrator: a preset, or names with commas. */
    commands?: string;
    /** pyorchestrate-web as installed without the `manifest` extra. */
    withoutYaml?: boolean;
    /** Another orchestrator than engine.py, which then ignores the options above. */
    program?: Program;
}

export interface Program {
    /** Writes what it needs in the folder, once, and returns the arguments of Python. */
    prepare: (folder: string, port: number) => Promise<string[]>;
    /** It ends on SIGTERM, not when its input closes. */
    signalled?: boolean;
    /** Every workload it creates, with the replicas that must be ready. */
    workloads: Record<string, number>;
}

const NO_YAML = "raise ModuleNotFoundError(\"No module named 'yaml'\", name='yaml')\n";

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

const stopEngine = (engine: Started, signalled = false) => stop(engine,
    () => (signalled ? engine.child.kill('SIGTERM') : engine.child.stdin?.end()));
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

/** The replicas ready of each workload, once the manifest can be read too. */
async function served(url: string, args: string[]) {
    const manifest = await fetch(`${url}/api/manifest`, { headers: authorization(args) })
        .then(response => response.ok, () => false);
    const found = await workloads(url, args).catch(() => []);
    return manifest && Object.fromEntries(found.map(item => [item.name, item.ready]));
}

/** Wait until the workloads of the program, or of the mockup, are as expected. */
async function ready(
    url: string, args: string[], { empty = false, program }: ConsoleOptions,
    processes: Started[],
): Promise<void> {
    const state = async () => {
        if (program) return served(url, args);
        // Without workloads there is only the answer to wait for.
        if (empty) return workloads(url, args).then(found => found.length, () => -1);
        const found = await workloads(url, args).catch(() => []);
        const of = (name: string) => found.find(item => item.name === name);
        return {
            collector: of('collector')?.ready,
            publisher: of('publisher')?.ready,
            report: of('nightly-report')?.result,
            cleanup: of('cleanup')?.result,
        };
    };
    const mockup = { collector: 3, publisher: 1, report: 'succeeded', cleanup: 'failed' };
    const expected = program?.workloads ?? (empty ? 0 : mockup);
    try {
        await expect.poll(state, { timeout: 20_000 }).toEqual(expected);
    } catch (error) {
        throw new Error(`${error}\n${processes.map(item => item.errors()).join('\n')}`);
    }
}

function engineArguments(
    { extras = [], empty, historyMaxEvents, commands }: ConsoleOptions,
) {
    const history = historyMaxEvents ? ['--history', String(historyMaxEvents)] : [];
    return [...extras.flatMap(name => ['--extra', name]), ...(empty ? ['--empty'] : []), ...history,
        ...(commands ? ['--commands', commands] : [])];
}

/** An orchestrator and a web server, until `use` is over. */
async function run(options: ConsoleOptions, use: (console: Console) => Promise<void>) {
    let args = options.server ?? [];
    const folder = await mkdtemp(join(tmpdir(), 'console-'));
    const [port, zmq] = [await freePort(), await freePort()];
    const address = `tcp://127.0.0.1:${zmq}`;
    const url = `http://127.0.0.1:${port}`;
    const program = await options.program?.prepare(folder, zmq)
        ?? [join(E2E, 'engine.py'), String(zmq), ...engineArguments(options)];
    // `-m` looks in the folder it is run from first, a script in its own.
    if (options.withoutYaml) await writeFile(join(folder, 'yaml.py'), NO_YAML);
    const startEngine = () => start(program, folder);
    const halt = () => stopEngine(engine, options.program?.signalled);
    const startServer = () => start(['-m', 'PyOrchestrate.web_interface.server',
        '--port', String(port), '--socket', address, ...args], folder);
    let server = startServer();
    let engine = startEngine();
    const wait = () => ready(url, args, options, [engine, server]);
    try {
        await wait();
        await use({
            url,
            engine: { address },
            tell: command => { engine.child.stdin?.write(`${command}\n`); },
            stopEngine: halt,
            startEngine: async () => {
                await halt();
                engine = startEngine();
                await wait();
            },
            restartServer: async next => {
                await stopServer(server);
                args = next;
                server = startServer();
                await wait();
            },
        });
    } finally {
        await Promise.all([halt(), stopServer(server)]);
        await rm(folder, { recursive: true, force: true });
    }
}

export const test = base.extend<{ options: ConsoleOptions; console: Console }>({
    options: [{}, { option: true }],
    console: async ({ options, context }, use) => run(options, async console => {
        await use(console);
        // A reading that a test relays may still be under way when the server stops.
        for (const page of context.pages()) await page.unrouteAll({ behavior: 'ignoreErrors' });
    }),
});

export { expect };
