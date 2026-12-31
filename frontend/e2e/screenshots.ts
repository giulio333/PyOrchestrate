// The pictures of the console in the docs, all of one scene: `npm run screenshots`.
// It takes about eleven minutes, the ports 5555 and 8001 and an installed Chrome. Not a test.
import { type ChildProcess, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { chromium, type Page } from '@playwright/test';

const E2E = fileURLToPath(new URL('.', import.meta.url));
const ROOT = resolve(E2E, '../..');
const PYTHON = process.env.PYTHON ?? resolve(ROOT, '.venv/bin/python');
const IMAGES = resolve(ROOT, 'docs/images');
// The default of the orchestrator: the header of the pages shows the address.
const ENGINE_PORT = 5555;
// Of the gateway of scene.py.
const GATEWAY_PORT = 8001;

const PAGES = [
    {
        name: 'overview', path: '/', height: 1232,
        shows: (page: Page) => page.getByText('cleanup failed at'),
    },
    {
        // With the dots that run along the lines.
        name: 'map', path: '/map', height: 1050, moves: true,
        shows: (page: Page) => page.getByLabel('Service sensors'),
    },
    {
        name: 'workload', path: '/workloads/collector', height: 1290,
        // The statistics come with a later reading than the replicas.
        shows: (page: Page) => page.getByRole('cell', { name: /MB$/ }).first(),
    },
    {
        name: 'agents', path: '/agents', height: 950,
        // The settings of the orchestrator are read on their own.
        shows: (page: Page) => page.getByText('Run mode', { exact: true }),
    },
    {
        name: 'agent-class', path: '/agents/__main__.Sensor', height: 1794,
        shows: (page: Page) => page.getByRole('heading', { name: 'Attributes' }),
    },
    {
        name: 'history', path: '/history', height: 850,
        shows: (page: Page) => page.getByTestId('events'),
    },
    {
        name: 'logs', path: '/logs', height: 900,
        shows: (page: Page) => page.getByText('RuntimeError: disk full').first(),
    },
    {
        name: 'manifest', path: '/manifest', height: 1000, shows: previewed,
    },
    {
        name: 'manifest-index', path: '/manifest', height: 1000, shows: edited,
    },
];

/** Another value in a ConfigMap, which is opened for it and stays so in the picture. */
async function editSite(page: Page) {
    await page.getByRole('heading', { name: 'site', exact: true }).getByRole('button').click();
    const source = page.getByRole('textbox', { name: 'site source' });
    await source.fill('floor-4');
    await source.blur();
    // Over its line, the name would be underlined.
    await page.mouse.move(0, 0);
}

/** The page of the manifest with a change previewed, and nothing applied. */
async function previewed(page: Page) {
    await editSite(page);
    await page.getByRole('button', { name: 'Preview changes' }).click();
    // The button waits a moment before it can be pressed, and the edit has scrolled the
    // page to the field.
    await page.locator('button:not([aria-disabled])', { hasText: /^Apply \d+ changes$/ }).waitFor();
    await page.evaluate(() => scrollTo(0, 0));
    return page.getByRole('heading', { level: 1 });
}

/** The same page with an edit and no preview: what is beside the form is its index. */
async function edited(page: Page) {
    await editSite(page);
    const index = page.getByRole('navigation', { name: 'On this page' });
    await index.getByText('1 edited').waitFor();
    await page.evaluate(() => scrollTo(0, 0));
    return index.getByRole('button', { name: 'Deployments' });
}

/** A free port, or `port` itself: an error if it is taken. */
async function free(port = 0): Promise<number> {
    const server = createServer().listen(port, '127.0.0.1');
    await once(server, 'listening').catch(() => {
        throw new Error(`Port ${port} is taken: stop what listens there.`);
    });
    const address = server.address();
    server.close();
    if (address === null || typeof address === 'string') throw new Error('no port');
    return address.port;
}

function python(args: string[], folder: string): ChildProcess {
    return spawn(PYTHON, args, {
        cwd: folder,
        env: { ...process.env, PYTHONPATH: ROOT },
        stdio: ['pipe', 'pipe', 'inherit'],
    });
}

/** Wait for the line that scene.py writes among its logs. */
async function set(scene: ChildProcess): Promise<void> {
    for await (const line of createInterface({ input: scene.stdout! })) {
        if (line === 'ready') {
            // Read on, or the logs fill the pipe and the scene stops.
            scene.stdout!.resume();
            return;
        }
    }
    throw new Error('scene.py ended before the scene was set');
}

/** A zone where it is early afternoon, so that the scene is all of one day. */
function zone(): string {
    const offset = ((14 - new Date().getUTCHours() + 36) % 24) - 12;
    // The sign of these names is the other way round.
    return `Etc/GMT${offset > 0 ? '-' : '+'}${Math.abs(offset)}`;
}

async function shoot(url: string): Promise<void> {
    const browser = await chromium.launch({ channel: 'chrome' });
    try {
        const timezoneId = zone();
        for (const { name, path, height, shows, moves } of PAGES) {
            const page = await browser.newPage({
                viewport: { width: 1440, height }, timezoneId,
                reducedMotion: moves ? 'no-preference' : 'reduce',
            });
            await page.goto(url + path);
            await (await shows(page)).waitFor();
            await page.evaluate(() => document.fonts.ready);
            for (const colorScheme of ['light', 'dark'] as const) {
                await page.emulateMedia({ colorScheme });
                // On a page that moves the colors take a moment to become those of the theme.
                await page.waitForFunction(() => !document.getAnimations()
                    .some(item => item instanceof CSSTransition));
                const file = join(IMAGES, `console-${name}-${colorScheme}.png`);
                await page.screenshot({ path: file });
                console.log(file);
            }
            await page.close();
        }
    } finally {
        await browser.close();
    }
}

async function main(): Promise<void> {
    await free(ENGINE_PORT);
    await free(GATEWAY_PORT);
    const port = await free();
    const folder = await mkdtemp(join(tmpdir(), 'console-'));
    const scene = python([join(E2E, 'scene.py'), String(ENGINE_PORT)], folder);
    let server: ChildProcess | undefined;
    try {
        console.log('Setting the scene: about eleven minutes.');
        await set(scene);
        server = python(['-m', 'PyOrchestrate.web_interface.server', '--port', String(port),
            '--socket', `tcp://127.0.0.1:${ENGINE_PORT}`, '--allow-control'], folder);
        server.stdout!.resume();
        const url = `http://127.0.0.1:${port}`;
        await answering(url);
        await shoot(url);
    } finally {
        server?.kill();
        scene.stdin!.end();
        if (scene.exitCode === null) await once(scene, 'exit');
        await rm(folder, { recursive: true, force: true });
    }
}

async function answering(url: string): Promise<void> {
    for (let tries = 0; tries < 100; tries += 1) {
        if (await fetch(`${url}/api/health`).then(found => found.ok, () => false)) return;
        await new Promise(done => setTimeout(done, 200));
    }
    throw new Error('pyorchestrate-web does not answer');
}

await main();
