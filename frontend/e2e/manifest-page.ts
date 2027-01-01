// The manifest page as a person meets it: what the tests find it by, and do with it.
// Nothing here looks at a class, an id or a data-* attribute, so it holds for
// whatever draws the page.
import { execFile } from 'node:child_process';
import { copyFile, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { freePort } from './ports';
import { type Console, type Program, expect as baseExpect, test as base } from './server';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;

// The page reads every 2 s, and an apply replaces agents.
export const expect = baseExpect.configure({ timeout: 15_000 });

/** The words that the page promises something with. */
export const WORDS = {
    preview: 'Preview changes',
    apply: /^Apply \d+ changes?$/,
    /** The checkbox that confirms removals. */
    confirm: /^Remove \d+ resources?$/,
    removed: 'Removed',
    added: 'Added',
    /** A row of something that stays, and differs. */
    changed: /from \S+ to \S/,
    /** A change of the replicas, in a row of the preview. */
    replicas: (from: number, to: number) => new RegExp(`replicas\\s*from ${from} to ${to}(?!\\d)`),
    /** The same change, made elsewhere. */
    elsewhere: (from: number, to: number) =>
        `deployments.system-disk.replicas, from ${from} to ${to}`,
};

// ---------------------------------------------------------------- orchestrators

export function changed(text: string, from: string, to: string): string {
    if (!text.includes(from)) throw new Error(`${from} is not in the text`);
    return text.replace(from, to);
}

/** `pyorchestrate run` on the example of the manifest, on ports of its own. */
export const EXAMPLE: Program = {
    prepare: async (folder, port) => {
        const example = join(ROOT, 'examples', 'projects', 'disk_monitor');
        await copyFile(join(example, 'agents.py'), join(folder, 'agents.py'));
        const text = await readFile(join(example, 'orchestrator.yaml'), 'utf8');
        const own = changed(changed(text, 'port: 5555', `port: ${port}`),
            'port: 8001', `port: ${await freePort()}`);
        await writeFile(join(folder, 'orchestrator.yaml'), own);
        return ['-m', 'PyOrchestrate.cli', 'run', '-f', 'orchestrator.yaml', '--agents', 'agents'];
    },
    signalled: true,
    workloads: { 'system-disk': 1, 'temp-disk': 1 },
};

const DISKS = Array.from({ length: 12 }, (_, i) => `disk-${String(i + 1).padStart(2, '0')}`);

/** The example with twelve more Deployments, `disk-01` to `disk-12`, that run nothing. */
export const LONG: Program = {
    ...EXAMPLE,
    prepare: async (folder, port) => {
        const args = await EXAMPLE.prepare(folder, port);
        const file = join(folder, 'orchestrator.yaml');
        const disks = DISKS.map(name => `  ${name}:\n    agent: DiskMonitor\n    replicas: 0\n`);
        const text = await readFile(file, 'utf8');
        await writeFile(file, changed(text, '\nservices:', `\n${disks.join('')}\nservices:`));
        return args;
    },
    workloads: { ...EXAMPLE.workloads, ...Object.fromEntries(DISKS.map(name => [name, 0])) },
};

/** A program that sets in code what a manifest cannot hold. */
export const CODE: Program = {
    prepare: async (_, port) => [`${ROOT}frontend/e2e/manifest_engine.py`, String(port)],
    workloads: { reporter: 1, nightly: 1 },
};

/** A program whose Job `download` has failed: its URL is wrong. `export` never ran. */
export const JOBS: Program = {
    prepare: async (_, port) => [`${ROOT}frontend/e2e/jobs_engine.py`, String(port)],
    workloads: { app: 1, download: 0, export: 0 },
};

/** A manifest with the same Job `download`, which has failed too. */
export const JOBS_FILE: Program = {
    prepare: async (folder, port) => {
        await copyFile(`${ROOT}frontend/e2e/jobs_engine.py`, join(folder, 'agents.py'));
        await writeFile(join(folder, 'orchestrator.yaml'), `version: 1
orchestrator:
  commands: {port: ${port}, allow: {cli: development, console: development}}
jobs:
  download:
    agent: Download
    config: {url: "https://example.com/wrong"}
`);
        return ['-m', 'PyOrchestrate.cli', 'run', '-f', 'orchestrator.yaml', '--agents', 'agents'];
    },
    signalled: true,
    workloads: { download: 0 },
};

const DEPENDENT_AGENTS = `from PyOrchestrate.agent import BaseThreadAgent


class Server(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Migrate(BaseThreadAgent):
    def execute(self):
        super().execute()
`;

/** `api` waits for the Job `migrate`, which waits for someone to run it. */
export const DEPENDENT: Program = {
    prepare: async (folder, port) => {
        await writeFile(join(folder, 'agents.py'), DEPENDENT_AGENTS);
        await writeFile(join(folder, 'orchestrator.yaml'), `version: 1
orchestrator:
  commands: {port: ${port}, allow: {cli: development, console: development}}
deployments:
  api: {agent: Server, replicas: 1, dependsOn: [migrate]}
  db: {agent: Server, replicas: 1}
jobs:
  migrate: {agent: Migrate, start: manual}
`);
        return ['-m', 'PyOrchestrate.cli', 'run', '-f', 'orchestrator.yaml', '--agents', 'agents'];
    },
    signalled: true,
    workloads: { db: 1, api: 0, migrate: 0 },
};

/** The same program, with Routes of which only one can be written in a manifest. */
export const CODE_WITH_ROUTES: Program = {
    prepare: async (_, port) => [`${ROOT}frontend/e2e/manifest_engine.py`, String(port),
        String(await freePort())],
    workloads: CODE.workloads,
};

/** The same program, with a gateway that has no Route yet. */
export const CODE_WITHOUT_ROUTES: Program = {
    prepare: async (_, port) => [`${ROOT}frontend/e2e/manifest_engine.py`, String(port),
        String(await freePort()), '0'],
    workloads: CODE.workloads,
};

interface Running {
    yaml: string;
    generation: number;
    view: { configMaps?: Record<string, Record<string, { string?: string; text?: string }>> };
    code_only: { path: string[]; text: string | null }[];
}

/** What the orchestrator says is running, asked past the page. */
export async function running(console: Console): Promise<Running> {
    const response = await fetch(`${console.url}/api/manifest`);
    expect(response.ok).toBe(true);
    return await response.json() as Running;
}

/** A change made elsewhere, of the kind the form makes. */
export async function applyElsewhere(console: Console, edits: unknown[]) {
    const post = async (path: string, body: unknown) => {
        const response = await fetch(`${console.url}/api/manifest/${path}`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        const answer = await response.json() as { yaml: string };
        expect(response.ok, JSON.stringify(answer)).toBe(true);
        return answer;
    };
    const live = await running(console);
    const { yaml: text } = await post('draft', { yaml: live.yaml, edits });
    await post('apply', { yaml: text, expected_generation: live.generation, prune: true });
}

export async function scale(console: Console, replicas: number) {
    await promisify(execFile)(PYTHON, ['-m', 'PyOrchestrate.cli', 'scale', 'system-disk',
        String(replicas), '--socket', console.engine.address], { cwd: ROOT });
}

// ---------------------------------------------------------------- what is on the page

const button = (page: Page, name: string | RegExp) =>
    page.getByRole('button', { name, exact: true });

export const press = (page: Page, name: string | RegExp) => button(page, name).click();
export const field = (page: Page, name: string) => page.getByLabel(name, { exact: true });
export const replicas = (page: Page) => field(page, 'system-disk replicas');
export const yaml = (page: Page) => page.getByRole('textbox', { name: 'Manifest as YAML' });
/** A text that can be seen, wherever the page puts it. */
export const shown = (page: Page, text: string | RegExp) =>
    page.getByText(text).filter({ visible: true });
/** What opens a resource: the button in its title. It is in `within`, or anywhere in the form. */
export const line = (page: Page, name: string, within?: string) => {
    const place: Page | Locator = within
        ? page.getByRole('region', { name: within, exact: true }) : page.getByRole('main');
    return place.getByRole('heading', { level: 3, name, exact: true }).getByRole('button');
};
export const discardButton = (page: Page) => button(page, 'Discard draft');
export const previewButton = (page: Page) => button(page, WORDS.preview);
export const applyButton = (page: Page) => button(page, WORDS.apply);
export const changes = (page: Page) =>
    page.getByRole('list', { name: 'Changes', exact: true }).getByRole('listitem');
export const change = (page: Page, resource: string) =>
    changes(page).filter({ hasText: resource });
export const elsewhere = (page: Page) =>
    page.getByRole('list', { name: 'Changed elsewhere' }).getByRole('listitem');

/** Holds true now and for a moment: nothing that only comes true later passes. */
export async function stays(page: Page, holds: () => Promise<boolean>) {
    for (let look = 0; look < 6; look++) {
        expect(await holds(), `look ${look + 1}`).toBe(true);
        await page.waitForTimeout(150);
    }
}

/** The button may be there and disabled, or not be there at all. */
const cannot = (page: Page, name: string | RegExp) => stays(page, async () =>
    await page.getByRole('button', { name, exact: true, disabled: false }).count() === 0);

export const cannotPreview = (page: Page) => cannot(page, WORDS.preview);
export const cannotApply = (page: Page) => cannot(page, WORDS.apply);

// ---------------------------------------------------------------- what a person does

const foldedLines = (page: Page) => page.getByRole('main')
    .getByRole('heading', { level: 3 }).getByRole('button', { expanded: false });

/** The page as it opens, with every resource folded. */
export async function visit(page: Page, console: Console) {
    await page.goto(`${console.url}/manifest`);
    await expect(foldedLines(page).first()).toBeVisible();
}

/** Opens every resource there is by now, for a test of the fields. Nothing keeps the focus. */
export async function unfold(page: Page) {
    await expect(page.getByRole('main').getByRole('heading', { level: 3 }).first()).toBeVisible();
    // Not one real click after the other: fourteen Deployments would take seconds.
    await foldedLines(page).evaluateAll(lines => {
        for (const line of lines) (line as HTMLElement).click();
        (document.activeElement as HTMLElement).blur();
        scrollTo(0, 0);
    });
    await expect(foldedLines(page)).toHaveCount(0);
}

/** The page with every resource open. */
export async function open(page: Page, console: Console, first = 'system-disk replicas') {
    await visit(page, console);
    await unfold(page);
    await expect(field(page, first)).toBeVisible();
}

/** Writes a value and leaves the field, which sends it. */
export async function set(page: Page, name: string, value: string) {
    await field(page, name).fill(value);
    await field(page, name).blur();
}

/** Types over a field and stays in it. */
export async function typeOver(page: Page, name: string, text: string) {
    await field(page, name).selectText();
    await page.keyboard.insertText(text);
}

/** Brings up a form that adds something, when it is still only its button. */
export async function openAdder(page: Page, name: string) {
    const cancel = page.getByRole('button', { name: `Cancel ${name}`, exact: true });
    if (!await cancel.isVisible()) await page.getByRole('button', { name, exact: true }).click();
    await expect(cancel).toBeVisible();
}

/** Looks at the YAML view, then goes back to the form. */
export async function expectYaml(page: Page, pattern: RegExp, found = true) {
    await press(page, 'YAML');
    // An empty text holds nothing, and proves nothing.
    await expect.poll(async () => {
        const text = await yaml(page).inputValue();
        return text !== '' && pattern.test(text) === found;
    }, `the YAML ${found ? 'holds' : 'has lost'} ${pattern}`).toBe(true);
    await press(page, 'Form');
}

export async function preview(page: Page) {
    await previewButton(page).click();
    await expect(changes(page).first()).toBeVisible();
    // From what and to what is said in words.
    await expect(page.getByRole('list', { name: 'Changes', exact: true }))
        .not.toContainText(/->|→/);
}

export async function discard(page: Page) {
    await discardButton(page).click();
    await expect(discardButton(page)).toBeHidden();
}

/** Holds the answers about the draft until the returned function is called. */
export async function holdDrafts(page: Page): Promise<() => void> {
    let release = () => {};
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/manifest/draft', async route => {
        await gate;
        await route.continue();
    });
    return release;
}

/** A real click, during which the answer to the edit it causes arrives. */
export async function pressThroughAnEdit(page: Page, name: string | RegExp) {
    await button(page, name).hover();
    const answered = page.waitForResponse('**/api/manifest/draft');
    await page.mouse.down();
    await (await answered).finished();
    // Two frames: the page has read the answer and drawn what it draws.
    await page.evaluate(() => new Promise(drawn => {
        requestAnimationFrame(() => requestAnimationFrame(drawn));
    }));
    await page.mouse.up();
}

/** Holds the readings of the running state; resolves once one is being held. */
export async function holdReadings(page: Page): Promise<() => void> {
    let release = () => {};
    let held = () => {};
    const gate = new Promise<void>(resolve => { release = resolve; });
    const asked = new Promise<void>(resolve => { held = resolve; });
    await page.route('**/api/manifest', async route => {
        held();
        await gate;
        await route.continue();
    });
    await asked;
    return release;
}

/** What a screen reader is told of the page: rolling figures are one number. */
export const heard = (page: Page) => page.locator('body').ariaSnapshot();

/** One field, or one Job, holds all of these in its own group, in whatever order. */
export async function together(page: Page, ...patterns: RegExp[]) {
    // The innermost ones: the group of a whole resource would hold its neighbours too.
    const fields = page.getByRole('main').getByRole('group')
        .filter({ hasNot: page.getByRole('group') });
    await expect.poll(async () => {
        const texts = await fields.evaluateAll(
            found => found.map(element => (element as HTMLElement).innerText));
        return texts.some(text => patterns.every(pattern => pattern.test(text)));
    }, `together: ${patterns.join(' ')}`).toBe(true);
}

export async function download(page: Page): Promise<string> {
    const started = page.waitForEvent('download');
    await press(page, 'Download YAML');
    return readFile(await (await started).path(), 'utf8');
}

// ---------------------------------------------------------------- on every test

const VIOLATION = 'Policy violation:';

/** No test may leave behind an error of the page, a dialog or a policy violation. */
export const test = base.extend<{ untroubled: void }>({
    untroubled: [async ({ page }, use) => {
        const troubles: string[] = [];
        page.on('pageerror', error => troubles.push(String(error)));
        page.on('dialog', dialog => {
            troubles.push(`Dialog: ${dialog.message()}`);
            void dialog.dismiss();
        });
        // Refused requests are logged too, and are part of the scenarios.
        page.on('console', message => {
            if (message.text().startsWith(VIOLATION)) troubles.push(message.text());
        });
        await page.addInitScript(prefix => {
            document.addEventListener('securitypolicyviolation', event => {
                console.error(`${prefix} ${event.violatedDirective} ${event.blockedURI}`);
            });
        }, VIOLATION);
        await use();
        expect(troubles).toEqual([]);
    }, { auto: true }],
});
