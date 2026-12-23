import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { type Console, expect, test } from './server';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;
const CONTROL = { server: ['--allow-control'] };
const NO_CONTROL = 'Start pyorchestrate-web with --allow-control to change anything.';
const ODD = 'a/b <i>x</i>';

async function cli(console: Console, ...args: string[]) {
    const { stdout } = await promisify(execFile)(PYTHON,
        ['-m', 'PyOrchestrate.cli', ...args, '--socket', console.engine.address], { cwd: ROOT });
    return stdout;
}

/** The data of an answer of the API. */
async function api<T>(console: Console, path: string, body?: unknown): Promise<T> {
    const response = await fetch(`${console.url}/api/${path}`, body === undefined ? undefined : {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    const answer = await response.json();
    expect(response.ok, JSON.stringify(answer)).toBe(true);
    return (answer.data ?? answer) as T;
}

const desired = async (console: Console, name: string) => (await api<{ desired_replicas: number }>(
    console, `workloads/${encodeURIComponent(name)}`)).desired_replicas;

/** Change the running manifest, as the Manifest page does. */
async function applyEdits(console: Console, edits: unknown[]) {
    const live = await api<{ yaml: string; generation: number }>(console, 'manifest');
    const draft = await api<{ yaml: string }>(
        console, 'manifest/draft', { yaml: live.yaml, edits });
    await api(console, 'manifest/apply',
        { yaml: draft.yaml, expected_generation: live.generation, prune: true });
}

/** What a screen reader is told of the element: the rolling figures are left out. */
function said(locator: Locator) {
    return locator.evaluate(element => {
        const copy = element.cloneNode(true) as Element;
        copy.querySelectorAll('[aria-hidden="true"]').forEach(hidden => hidden.remove());
        return copy.textContent!.replace(/\s+/g, ' ').trim();
    });
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const note = (page: Page) => page.getByTestId('note');
const rows = (page: Page) => page.locator('tbody tr');
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const more = (page: Page) => button(page, 'One more');
const less = (page: Page) => button(page, 'One less');
const main = (page: Page) => scaleBox(page).locator('button').last();
const stepper = (page: Page) => page.getByRole('group', { name: 'Replicas' }).getByRole('status');
const scaleBox = (page: Page) => page.getByRole('region', { name: 'Scale' });
const settings = (page: Page) => page.getByRole('region', { name: 'Settings' });
const fact = (page: Page, text: string, timeout = 15_000) => expect.poll(
    () => said(page.getByTestId('fact')), { timeout }).toBe(text);

async function open(page: Page, console: Console, name: string, search = '') {
    await page.goto(`${console.url}/workloads/${encodeURIComponent(name)}${search}`);
    await expect(heading(page)).toHaveText(name, { timeout: 20_000 });
}

test('shows the runs and the replicas of a Deployment', async ({ page, console }) => {
    await open(page, console, 'collector');
    await expect(page).toHaveTitle('collector | PyOrchestrate');
    await fact(page, '3 of 3 ready');
    await expect(note(page)).toHaveText('Revision 1');
    const timeline = page.getByRole('region', { name: 'Runs over time' });
    await expect(timeline.getByRole('button')).toHaveCount(3);
    await expect(timeline.getByText('Runs', { exact: true })).toBeVisible();
    await timeline.getByRole('button').first().focus();
    await expect(page.getByTestId('fact')).toHaveText(/^collector(-|$)/);
    await expect(note(page)).toHaveText(/^Revision 1, running since \d\d:\d\d$/);
    await expect(page.getByRole('heading', { name: 'Replicas' })).toBeVisible();
    await expect(page.locator('thead th')).toHaveText(
        ['Name', 'Process', 'Uptime', 'CPU', 'Memory']);
    await expect(rows(page)).toHaveCount(3);
    for (const row of await rows(page).all()) {
        await expect(row.locator('th')).toHaveText(/^collector(-|$)/);
        await expect(row.locator('td')).toHaveText(
            [/^\d+$/, /^\d+ (s|min)/, /^\d+\.\d%$/, /^\d+\.\d MB$/]);
    }
});

test('measures nothing of a replica in a thread', async ({ page, console }) => {
    await open(page, console, 'publisher');
    await expect(rows(page).locator('td')).toHaveText(
        ['Thread', /^\d+ (s|min)/, 'Not measured', 'Not measured']);
});

test.describe('with slow replicas', () => {
    test.use({ options: { ...CONTROL, extras: ['slow'] } });

    test('scales only when told to, and says what is going on', async ({ page, console }) => {
        await open(page, console, 'collector');
        await expect(main(page)).toHaveText('Scale');
        await expect(main(page)).toHaveAttribute('aria-disabled', 'true');
        await more(page).click();
        await more(page).click();
        await expect(main(page)).toHaveText('Scale to 5');
        await expect(scaleBox(page)).toContainText('6 worker slots left for other workloads');
        await page.waitForTimeout(2500);
        expect(await desired(console, 'collector')).toBe(3);
        await main(page).click();
        await expect(main(page)).toHaveText('Starting 2 replicas');
        await expect(main(page)).toHaveAttribute('aria-disabled', 'true');
        await fact(page, '5 of 5 ready', 20_000);
        await expect(main(page)).toHaveText('Scale');
        expect(await cli(console, 'workload-status', 'collector'))
            .toMatch(/desired_replicas\W+5/);
        await less(page).click();
        await less(page).click();
        await expect(main(page)).toHaveText('Scale to 3');
        await main(page).click();
        await fact(page, '3 of 3 ready');
        await expect(rows(page)).toHaveCount(3);
    });

    test('counts the slots of the replicas still starting', async ({ page, console }) => {
        await open(page, console, 'collector');
        await cli(console, 'scale', 'collector', '6');
        await fact(page, '3 of 6 ready');
        await expect(scaleBox(page)).toContainText('5 worker slots left for other workloads');
    });

    test('shows a new revision and the settings', async ({ page, console }) => {
        // A rollout of slow replicas, one at a time.
        test.setTimeout(90_000);
        await open(page, console, 'collector');
        await expect(settings(page).locator('dt')).toHaveText(['Agent', 'source']);
        await expect(settings(page).locator('dd').last()).toHaveText('floor-2 site');
        await expect(settings(page).getByRole('link', { name: 'Edit in the manifest' }))
            .toHaveAttribute('href', '/manifest');
        await applyEdits(console,
            [{ op: 'set', path: ['deployments', 'collector', 'config', 'interval'], text: '10.0' }]);
        // The replicas not yet replaced say which revision they run.
        await expect(rows(page).first().locator('th')).toContainText('Revision 1');
        await expect(settings(page).locator('dt')).toHaveText(['Agent', 'interval', 'source']);
        await expect(settings(page).locator('dd').nth(1)).toHaveText('10.0');
        await expect(note(page)).toHaveText(/^Revision 2, rolled out at \d\d:\d\d$/,
            { timeout: 40_000 });
    });
});

test.describe('with control', () => {
    test.use({ options: CONTROL });

    test('stops at the last free slot', async ({ page, console }) => {
        await open(page, console, 'collector');
        await expect(scaleBox(page)).toContainText('8 worker slots left for other workloads');
        for (let value = 4; value <= 10; value += 1) await more(page).click();
        await expect(scaleBox(page)).toContainText('1 worker slot left for other workloads');
        await more(page).click();
        await expect(scaleBox(page)).toContainText('No worker slots left');
        await expect(more(page)).toHaveAttribute('aria-disabled', 'true');
        await expect(stepper(page)).toHaveText('11 replicas');
    });

    test('keeps what was chosen while someone else scales', async ({ page, console }) => {
        await open(page, console, 'collector');
        await more(page).click();
        await cli(console, 'scale', 'collector', '5');
        await fact(page, '5 of 5 ready');
        await expect(stepper(page)).toHaveText('4 replicas');
        await expect(main(page)).toHaveText('Scale to 4');
        await cli(console, 'scale', 'collector', '4');
        await expect(main(page)).toHaveText('Scale');
        // Nothing is chosen any more: the stepper follows again.
        await cli(console, 'scale', 'collector', '2');
        await expect(stepper(page)).toHaveText('2 replicas');
        await expect(main(page)).toHaveText('Scale');
    });

    test('presses nothing while the orchestrator is away', async ({ page, console }) => {
        test.setTimeout(90_000);
        await open(page, console, 'collector');
        await more(page).click();
        await console.stopEngine();
        await expect(page.locator('[data-stale]')).toBeVisible({ timeout: 40_000 });
        for (const control of [more(page), less(page), main(page)]) {
            await expect(control).toHaveAttribute('aria-disabled', 'true');
        }
    });

    test('says when a press got no answer', async ({ page, console }) => {
        await open(page, console, 'collector');
        await page.route('**/api/workloads/collector/scale', route => route.abort());
        await more(page).click();
        await main(page).click();
        await expect(page.getByRole('alert')).toHaveText(
            'No answer. The orchestrator may have done it: the figures here will tell.');
        await expect(stepper(page)).toHaveText('3 replicas');
        await less(page).click();
        await expect(page.getByRole('alert')).toBeHidden();
    });

    test('leaves the settings out when they cannot be read', async ({ page, console }) => {
        await page.route('**/api/manifest', route => route.fulfill(
            { status: 501, json: { detail: 'no manifest extra' } }));
        await open(page, console, 'collector');
        await expect(main(page)).toBeVisible();
        await expect(settings(page)).toHaveCount(0);
        await expect(page.locator('[data-stale]')).toHaveCount(0);
    });

    test('says there is no such workload', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/ghost`);
        await expect(heading(page)).toHaveText('There is no workload called "ghost"',
            { timeout: 20_000 });
        await page.locator('main').getByRole('link', { name: 'Overview' }).click();
        await expect(page).toHaveURL(`${console.url}/`);
        await expect(heading(page)).toBeFocused();
    });

    test('takes the focus to the heading from the search of the same page',
        async ({ page, console }) => {
            await open(page, console, 'collector');
            const box = page.getByRole('combobox', { name: 'Search' });
            await box.fill('collector');
            await page.getByRole('option').first().click();
            await expect(heading(page)).toBeFocused();
            // Enter on the option the press was released from chooses that one.
            await box.fill('l');
            const second = page.getByRole('option').nth(1);
            const label = (await second.textContent())!;
            await second.hover();
            await page.mouse.down();
            await page.mouse.move(5, 500);
            await page.mouse.up();
            await page.keyboard.press('Enter');
            await expect(heading(page)).not.toHaveText('collector');
            expect(label).toContain(await heading(page).textContent() as string);
            // A press released elsewhere: the keys still work from the option.
            await box.fill('collector');
            await page.getByRole('option').first().hover();
            await page.mouse.down();
            await page.mouse.move(5, 500);
            await page.mouse.up();
            await page.keyboard.press('Escape');
            await expect(page.getByRole('option')).toHaveCount(0);
            await expect(box).toBeFocused();
        });

    test('does not widen a phone', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await open(page, console, 'collector');
        await expect(rows(page)).toHaveCount(3);
        await expect(settings(page)).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    });
});

test.describe('with a workload that is slow to stop', () => {
    test.use({ options: { ...CONTROL, extras: ['lingering'] } });

    test('says why a scale is refused, and shows what is true', async ({ page, console }) => {
        await open(page, console, 'lingering');
        await more(page).click();
        await applyEdits(console, [{ op: 'remove', path: ['deployments', 'lingering'] }]);
        await main(page).click();
        await expect(page.getByRole('alert')).toContainText('lingering');
        await expect(stepper(page)).toHaveText('1 replica');
        await expect(main(page)).toHaveText('Scale');
        await expect(heading(page)).toHaveText('There is no workload called "lingering"',
            { timeout: 20_000 });
    });
});

test.describe('with a Job that goes on', () => {
    test.use({ options: { ...CONTROL, extras: ['export'] } });

    const keep = (page: Page) => button(page, 'Keep it');

    test('cancels it after asking', async ({ page, console }) => {
        await open(page, console, 'export');
        await fact(page, 'Running');
        await expect(note(page)).toHaveText(/^Since \d\d:\d\d$/);
        await expect(page.getByRole('heading', { name: 'Running now' })).toBeVisible();
        await expect(rows(page)).toHaveCount(1);
        await expect(scaleBox(page)).toHaveCount(0);
        await expect(settings(page)).toHaveCount(0);
        await button(page, 'Cancel').click();
        await expect(page.getByText('Cancel export? It will not run again.')).toBeVisible();
        await expect(keep(page)).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(button(page, 'Cancel')).toBeFocused();
        await button(page, 'Cancel').press('Enter');
        await keep(page).press('Enter');
        await expect(button(page, 'Cancel')).toBeFocused();
        await button(page, 'Cancel').press('Enter');
        await button(page, 'Cancel export').click();
        await fact(page, 'Stopped');
        await expect(button(page, 'Cancel')).toHaveCount(0);
        await expect(heading(page)).toBeFocused();
        await expect(rows(page)).toHaveCount(0);
        expect(await cli(console, 'workload-status', 'export')).toMatch(/cancelled/);
    });

    test('takes the focus to the heading when it ends while asking',
        async ({ page, console }) => {
            await open(page, console, 'export');
            await button(page, 'Cancel').click();
            await expect(keep(page)).toBeFocused();
            await cli(console, 'cancel', 'export');
            await fact(page, 'Stopped');
            await expect(heading(page)).toBeFocused();
        });
});

test.describe('of Jobs that ended', () => {
    test('tells how', async ({ page, console }) => {
        await open(page, console, 'cleanup');
        await fact(page, 'Failed');
        await expect(note(page)).toHaveText(/disk full.*at \d\d:\d\d$/);
        await expect(page.locator('aside section')).toHaveCount(0);
        await open(page, console, 'nightly-report');
        await fact(page, 'Done');
        await expect(note(page)).toHaveText(/^Ran .+, done at \d\d:\d\d$/);
    });
});

test.describe('without control', () => {
    test.use({ options: { extras: ['export'] } });

    test('offers nothing and says why', async ({ page, console }) => {
        for (const name of ['collector', 'export']) {
            await open(page, console, name);
            await expect(page.locator('aside')).toContainText(NO_CONTROL);
            await expect(page.locator('aside button')).toHaveCount(0);
        }
    });
});

for (const [commands, why] of [
    ['production', 'The orchestrator does not allow scale and cancel: add scale_workload and '
        + 'cancel_job to its command permissions, or use the development preset.'],
    ['commands,list_workloads,workload_status,ps,history,cancel_job',
        'The orchestrator does not allow scaling: add scale_workload to its command permissions.'],
] as const) {
    test.describe(`with the commands ${commands}`, () => {
        test.use({ options: { ...CONTROL, commands } });

        test('offers no scaling and says why', async ({ page, console }) => {
            await open(page, console, 'collector');
            await expect(scaleBox(page)).toContainText(why);
            await expect(page.locator('aside button')).toHaveCount(0);
            // Statistics that are refused leave their cells empty.
            await expect(rows(page)).toHaveCount(3);
            await expect(page.locator('[data-stale]')).toHaveCount(0);
        });
    });
}

test.describe('with an odd name', () => {
    test.use({ options: { extras: ['odd'] } });

    test('opens from its link and after a reload', async ({ page, console }) => {
        await page.goto(console.url);
        await page.locator('aside').getByRole('link', { name: /a\/b/ }).click();
        await expect(heading(page)).toHaveText(ODD);
        await fact(page, '1 of 1 ready');
        await page.getByRole('button', { name: '1 h' }).click();
        await page.reload();
        await expect(heading(page)).toHaveText(ODD);
        await expect(page.getByRole('button', { name: '1 h' }))
            .toHaveAttribute('aria-pressed', 'true');
        await expect(page.locator('i')).toHaveCount(0);
        await expect(page).toHaveTitle(`${ODD} | PyOrchestrate`);
    });
});

/** What had the shared name when each view transition of the page was ready. */
async function watchTransitions(page: Page) {
    await page.addInitScript(() => {
        const seen: string[] = [];
        Object.assign(window, { seen });
        const real = document.startViewTransition.bind(document);
        const named = () => [...document.querySelectorAll('h1, aside span')]
            .filter(element => getComputedStyle(element).viewTransitionName === 'workload-name')
            .map(element => element.tagName).join();
        document.startViewTransition = (update: never) => {
            const before = named();
            const transition = real(update);
            transition.ready.then(() => seen.push(`${before}>${named()}`),
                (error: Error) => seen.push(`aborted ${error.message}`));
            return transition;
        };
    });
    return () => page.evaluate(() => (window as unknown as { seen: string[] }).seen);
}

const sharedNames = (page: Page) => page.evaluate(() => [...document.querySelectorAll('*')]
    .filter(element => getComputedStyle(element).viewTransitionName === 'workload-name').length);

for (const name of ['collector', 'nightly-report', ODD]) {
    test.describe(`from the Overview to ${name}`, () => {
        test.use({ options: { extras: ['odd'] } });

        test('the name becomes the title, and back', async ({ page, console }) => {
            const refused: string[] = [];
            page.on('console', message => {
                if (message.type() === 'error') refused.push(message.text());
            });
            const seen = await watchTransitions(page);
            await page.goto(console.url);
            const link = page.locator('aside').getByRole('link')
                .filter({ hasText: name });
            await link.click();
            await expect(heading(page)).toHaveText(name);
            await expect.poll(seen).toEqual(['SPAN>H1']);
            await expect.poll(() => sharedNames(page)).toBe(0);
            await page.getByRole('navigation').getByRole('link', { name: 'Overview' }).click();
            await expect.poll(seen).toEqual(['SPAN>H1', 'H1>SPAN']);
            await expect.poll(() => sharedNames(page)).toBe(0);
            expect(refused).toEqual([]);
        });
    });
}

test('with reduced motion the page just changes', async ({ page, console }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const seen = await watchTransitions(page);
    await page.goto(console.url);
    await page.locator('aside').getByRole('link').filter({ hasText: 'collector' }).click();
    await expect(heading(page)).toHaveText('collector');
    await page.getByRole('navigation').getByRole('link', { name: 'Overview' }).click();
    await expect(heading(page)).toHaveText('Overview');
    expect(await seen()).toEqual([]);
});

test.describe('with two names that differ only in case', () => {
    test.use({ options: { extras: ['twins'] } });

    test('the page still changes, with nothing moving', async ({ page, console }) => {
        const seen = await watchTransitions(page);
        await page.goto(console.url);
        await page.locator('aside').getByRole('link').filter({ hasText: /twin/i }).first().click();
        await expect(heading(page)).toHaveText(/^twin$/i);
        // Only the title takes the name: the transition is not given up.
        await expect.poll(seen).toEqual(['>H1']);
    });
});
