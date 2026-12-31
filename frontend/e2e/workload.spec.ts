import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { type Console, expect, test } from './server';
import { timed } from './times';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;
const CONTROL = { server: ['--allow-control'] };
const NO_CONTROL = 'Start pyorchestrate-web with --allow-control to change anything.';
const ODD = 'a/b <i>x</i>';

async function cli(console: Console, ...args: string[]) {
    const options = ['--format', 'json', '--socket', console.engine.address];
    const { stdout } = await promisify(execFile)(PYTHON,
        ['-m', 'PyOrchestrate.cli', ...args, ...options], { cwd: ROOT });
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
const again = (page: Page) => page.getByRole('region', { name: 'Run again' });
const settings = (page: Page) => page.getByRole('region', { name: 'Settings' });
/** The box of the agent class, where there is none with the settings. */
const agent = (page: Page) => page.getByRole('region', { name: 'Agent', exact: true });
const fact = (page: Page, text: string, timeout = 15_000) => expect.poll(
    () => said(page.getByTestId('fact')), { timeout }).toBe(text);

const runs = (page: Page) =>
    page.getByRole('region', { name: 'Runs over time' }).getByRole('button');

/** Hold what the page asks of the address, until the returned function is called. */
async function held(page: Page, address: string): Promise<() => void> {
    let release = () => {};
    const over = new Promise<void>(done => { release = done; });
    await page.route(address, async route => {
        await over;
        // Given up by the page meanwhile, or by the end of the test.
        await route.continue().catch(() => {});
    });
    return release;
}

/** To another workload through the search, without loading the page again. */
async function goTo(page: Page, name: string) {
    await page.getByRole('combobox', { name: 'Search' }).fill(name);
    await page.getByRole('listbox').getByRole('option', { name, exact: true }).click();
    await expect(heading(page)).toHaveText(name);
}

async function open(page: Page, console: Console, name: string, search = '') {
    await page.goto(`${console.url}/workloads/${encodeURIComponent(name)}${search}`);
    await expect(heading(page)).toHaveText(name, { timeout: 20_000 });
}

test.describe('capabilities that no Service leads to', () => {
    test.use({ options: { extras: ['classes'] } });

    test('are told, and that nobody can call them', async ({ page, console }) => {
        await open(page, console, 'sampler');
        const offered = page.getByRole('region', { name: 'Capabilities' });
        await expect(offered).toContainText('No Service, so nobody can call them');
        await expect(offered.getByRole('listitem')).toContainText(['reading(digits?: integer) → number']);
        await expect(offered).not.toContainText('HTTP');
    });
});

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
    await expect(note(page)).toHaveText(timed('^Revision 1, running since <time>$'));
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

test('leads to the logs of the workload, and to those of each replica', async ({ page, console }) => {
    await open(page, console, 'collector');
    const logs = page.getByRole('main').getByRole('link', { name: 'Logs', exact: true });
    await expect(logs).toHaveAttribute('href', '/logs?workload=collector');
    const names = await rows(page).locator('th span[title]')
        .evaluateAll(all => all.map(name => name.getAttribute('title')!));
    expect(names).toHaveLength(3);
    for (const name of names) {
        const link = page.getByRole('link', { name: `Logs of ${name}`, exact: true });
        await expect(link).toHaveAttribute('href', `/logs?agent=${name}`);
        // The table is read as before.
        await expect(page.getByRole('rowheader', { name, exact: true })).toHaveCount(1);
    }
    const longest = names.reduce((a, b) => (a.length > b.length ? a : b));
    await page.getByRole('link', { name: `Logs of ${longest}`, exact: true }).click();
    await expect(heading(page)).toHaveText('Logs');
    await expect(heading(page)).toBeFocused();
    await expect(page.getByRole('combobox', { name: 'Agent' })).toHaveValue(longest);
    const lines = page.getByRole('log').locator('li');
    await expect(lines.first()).toBeVisible();
    const others = lines.filter({ hasNot: page.locator(`span[title="${longest}"]`) });
    await expect(others).toHaveCount(0);
});

test('leads to the logs of a Job that has ended', async ({ page, console }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await open(page, console, 'cleanup');
    await expect(rows(page)).toHaveCount(0);
    await page.getByRole('main').getByRole('link', { name: 'Logs', exact: true }).click();
    await expect(page).toHaveURL(`${console.url}/logs?workload=cleanup`);
    await expect(page.getByRole('log')).toContainText('RuntimeError: disk full');
    await expect(page.getByRole('log')).not.toContainText('collector');
});

test('says that a replica in a thread is not measured', async ({ page, console }) => {
    await open(page, console, 'publisher');
    await expect(rows(page).locator('td')).toHaveText([/^\d+ (s|min)/]);
    await expect(page.getByText('It runs in a thread, so its CPU and memory are not measured.'))
        .toBeVisible();
});

test('shortens the name of a replica in the middle, and keeps its end', async ({
    page, console,
}) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, console, 'collector');
    const names = rows(page).locator('th span[title]');
    await expect(names).toHaveCount(3);
    const measured = () => names.evaluateAll(all => all.map(name => {
        const [head, tail] = [...name.children] as HTMLElement[];
        const cell = name.closest('th')!.getBoundingClientRect();
        const box = tail?.getBoundingClientRect();
        return {
            title: name.getAttribute('title')!,
            text: name.textContent,
            tail: tail?.textContent ?? null,
            inside: !box || (box.left >= cell.left && box.right <= cell.right + 0.5
                && tail!.scrollWidth <= tail!.clientWidth + 1),
            // Room for some of the name before the dots.
            shown: head?.getBoundingClientRect().width ?? 0,
        };
    }));
    // Of the 32 digits after the name of the workload, those that tell the replicas apart.
    const shortened = (name: string) => name.replace(/[0-9a-f]{24}(?=[0-9a-f]{8}$)/, '…');
    const long = async () => (await measured()).filter(item => item.title.length > 12);
    expect((await long()).length).toBeGreaterThanOrEqual(2);
    for (const width of [900, 390]) {
        await page.setViewportSize({ width, height: 900 });
        for (const item of await long()) {
            expect(item, `at ${width} px`).toMatchObject({
                text: shortened(item.title), tail: item.title.slice(-8), inside: true,
            });
            expect(item.shown, `at ${width} px`).toBeGreaterThanOrEqual(40);
        }
        for (const item of await measured()) expect(item.text).toBe(shortened(item.title));
        // At 900 px all the columns are still in sight; a phone scrolls the table.
        if (width === 900) {
            expect(await page.getByRole('table').evaluate(table =>
                table.parentElement!.scrollWidth - table.parentElement!.clientWidth)).toBe(0);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    }
    // What is read out is the name in one piece.
    for (const item of await measured()) {
        await expect(page.getByRole('rowheader', { name: item.title, exact: true }))
            .toHaveCount(1);
    }
    // A name that fits, stood in for one of them, is not cut and has no gap.
    const fitting = await names.last().evaluate(name => {
        const [head, tail] = [...name.children] as HTMLElement[];
        head!.textContent = 'ab-';
        return {
            cut: head!.scrollWidth > head!.clientWidth,
            gap: tail!.getBoundingClientRect().left - head!.getBoundingClientRect().right,
        };
    });
    expect(fitting.cut).toBe(false);
    expect(Math.abs(fitting.gap)).toBeLessThan(1);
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
        await expect(note(page)).toHaveText(timed('^Revision 2, rolled out at <time>$'),
            { timeout: 40_000 });
    });
});

test.describe('with control', () => {
    test.use({ options: CONTROL });

    test('asks once more before a scale to 0', async ({ page, console }) => {
        await open(page, console, 'collector');
        for (let value = 2; value >= 0; value -= 1) await less(page).click();
        const scaleToZero = button(page, 'Scale to 0');
        const keep = button(page, 'Keep them');
        const question = scaleBox(page).getByRole('group', {
            name: 'Scale collector to 0? None of its replicas will run.',
        });
        await scaleToZero.click();
        await expect(question).toBeVisible();
        await expect(keep).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(question).toBeHidden();
        await expect(scaleToZero).toBeFocused();
        await scaleToZero.press('Enter');
        await keep.click();
        await expect(scaleToZero).toBeFocused();
        await expect(stepper(page)).toHaveText('0 replicas');
        expect(await desired(console, 'collector')).toBe(3);
        // Another choice takes the question away, and leaves the focus alone.
        await scaleToZero.click();
        await more(page).click();
        await expect(question).toBeHidden();
        await expect(more(page)).toBeFocused();
        await less(page).click();
        await expect(question).toBeHidden();
        await scaleToZero.click();
        await scaleToZero.click();
        await expect(question).toBeHidden();
        await expect(main(page)).toBeFocused();
        await fact(page, 'No replicas');
        expect(await desired(console, 'collector')).toBe(0);
    });

    test('says when the orchestrator may end', async ({ page, console }) => {
        await cli(console, 'scale', 'publisher', '0');
        await open(page, console, 'collector');
        for (let value = 2; value >= 0; value -= 1) await less(page).click();
        await button(page, 'Scale to 0').click();
        await expect(scaleBox(page)).toContainText(
            'Scale collector to 0? None of its replicas will run. '
            + 'Nothing else is running, so the orchestrator may end.');
    });

    test('says that replicas wait for a slot', async ({ page, console }) => {
        await open(page, console, 'collector');
        await cli(console, 'scale', 'collector', '14');
        // Eight agents in processes of their own start first.
        await expect(note(page)).toHaveText('3 replicas of collector are waiting for a slot',
            { timeout: 20_000 });
    });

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

    test('does not send a choice that no longer fits', async ({ page, console }) => {
        await open(page, console, 'collector');
        for (let value = 4; value <= 11; value += 1) await more(page).click();
        await expect(main(page)).not.toHaveAttribute('aria-disabled', 'true');
        await cli(console, 'scale', 'publisher', '5');
        await expect(scaleBox(page)).toContainText('Only 4 worker slots are free');
        await expect(main(page)).toHaveText('Scale to 11');
        await expect(main(page)).toHaveAttribute('aria-disabled', 'true');
        await expect(more(page)).toHaveAttribute('aria-disabled', 'true');
        await less(page).click();
        await expect(stepper(page)).toHaveText('10 replicas');
        await more(page).click({ force: true });
        await expect(stepper(page)).toHaveText('10 replicas');
        await cli(console, 'scale', 'publisher', '1');
        await expect(main(page)).toHaveText('Scale to 10');
        await expect(main(page)).not.toHaveAttribute('aria-disabled', 'true');
        expect(await desired(console, 'collector')).toBe(3);
    });

    test('opens another workload with nothing chosen', async ({ page, console }) => {
        await open(page, console, 'collector');
        await more(page).click();
        await goTo(page, 'publisher');
        await expect(stepper(page)).toHaveText('1 replica');
        await expect(main(page)).toHaveText('Scale');
        await goTo(page, 'collector');
        await expect(stepper(page)).toHaveText('3 replicas');
    });

    test('keeps the settings when a new version gets no answer', async ({ page, console }) => {
        await open(page, console, 'collector');
        await expect(settings(page).locator('dt')).toHaveText(['Agent', 'source']);
        let lost = 0;
        await page.route('**/api/manifest', route => { lost += 1; return route.abort(); });
        await cli(console, 'scale', 'collector', '4');
        await expect.poll(() => lost).toBeGreaterThan(0);
        await page.waitForTimeout(500);
        await expect(settings(page).locator('dt')).toHaveText(['Agent', 'source']);
        // No space of its own: the values end where those with a chip do.
        expect(await settings(page).locator('dd').first().textContent()).toBe('Collector');
    });

    test('does not widen a phone with a long label', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.route('**/api/manifest', async route => {
            const response = await route.fetch();
            const body = await response.json();
            body.view.deployments.collector.config = { ['x'.repeat(120)]: { string: 'y' } };
            await route.fulfill({ response, json: body });
        });
        await open(page, console, 'collector');
        await expect(settings(page)).toContainText('xxxx');
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    });

    for (const [control, name] of [
        ['swap', 'publisher'], ['remove', 'publisher'],
    ] as const) {
        test(`takes the focus to the heading after a ${control} under a control`,
            async ({ page, console }) => {
                await open(page, console, name);
                await more(page).focus();
                console.tell(`${control} ${name}`);
                if (control === 'swap') await expect(scaleBox(page)).toHaveCount(0);
                else await expect(heading(page)).toContainText('no workload');
                await expect(heading(page)).toBeFocused();
            });
    }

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
        await page.route('**/api/manifest*', route => route.fulfill(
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
            await page.getByRole('listbox').getByRole('option').first().click();
            await expect(heading(page)).toBeFocused();
            // Enter on the option the press was released from chooses that one.
            await box.fill('l');
            const second = page.getByRole('listbox').getByRole('option').nth(1);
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
            await page.getByRole('listbox').getByRole('option').first().hover();
            await page.mouse.down();
            await page.mouse.move(5, 500);
            await page.mouse.up();
            await page.keyboard.press('Escape');
            await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(0);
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

test.describe('when control is withdrawn', () => {
    test.use({ options: CONTROL });

    test('a refused press gives way to the reason', async ({ page, console }) => {
        await open(page, console, 'collector');
        await more(page).click();
        // No reading fails or ends while the server restarts: the press finds out.
        const release = await held(page, '**/api/workloads');
        await console.restartServer([]);
        await main(page).click();
        await expect(scaleBox(page)).toContainText(NO_CONTROL);
        await expect(page.locator('aside button')).toHaveCount(0);
        await expect(heading(page)).toBeFocused();
        release();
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
        await expect(note(page)).toHaveText(timed('^Since <time>$'));
        await expect(page.getByRole('heading', { name: 'Running now' })).toBeVisible();
        await expect(rows(page)).toHaveCount(1);
        await expect(scaleBox(page)).toHaveCount(0);
        await expect(settings(page)).toContainText('Export');
        await button(page, 'Cancel').click();
        await expect(page.getByText('Cancel export? Its run stops and is not retried.')).toBeVisible();
        await expect(keep(page)).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(button(page, 'Cancel')).toBeFocused();
        await button(page, 'Cancel').press('Enter');
        await keep(page).press('Enter');
        await expect(button(page, 'Cancel')).toBeFocused();
        await button(page, 'Cancel').press('Enter');
        await button(page, 'Cancel export').click();
        await fact(page, 'Stopped');
        await expect(again(page).getByRole('heading', { name: 'Run again' })).toBeVisible();
        await expect(button(page, 'Cancel')).toHaveCount(0);
        await expect(heading(page)).toBeFocused();
        await expect(rows(page)).toHaveCount(0);
        expect(await cli(console, 'workload-status', 'export')).toMatch(/cancelled/);
    });

    test('runs it again once it is cancelled', async ({ page, console }) => {
        await open(page, console, 'export');
        await cli(console, 'cancel', 'export');
        await fact(page, 'Stopped');
        await expect(runs(page)).toHaveCount(1);
        // What the press leads to, before and after the answer: no reading comes yet.
        const readings = await held(page, '**/api/workloads');
        const answer = await held(page, '**/api/workloads/export/run');
        await button(page, 'Run again').press('Enter');
        const starting = button(page, 'Starting');
        await expect(starting).toHaveAttribute('aria-disabled', 'true');
        await expect(starting).toBeFocused();
        const answered = page.waitForResponse('**/api/workloads/export/run');
        answer();
        await answered;
        await expect(starting).toBeVisible();
        readings();

        await fact(page, 'Running');
        await expect(heading(page)).toBeFocused();
        await expect(again(page)).toHaveCount(0);
        await expect(rows(page)).toHaveCount(1);
        // On one row, the one that was cancelled and the one that runs.
        await expect(runs(page)).toHaveCount(2);
        await expect(page.locator('main [data-row]')).toHaveCount(1);
        // Which is a run as any other.
        await button(page, 'Cancel').click();
        await button(page, 'Cancel export').click();
        await fact(page, 'Stopped');
        await expect(button(page, 'Run again')).toBeVisible();
    });

    for (const [how, answer, words] of [
        ['a refused cancel', { json: { status: 'error', code: 409, error: 'It is busy' },
            status: 409 }, 'It is busy'],
        ['a cancel without an answer', null,
            'No answer. The orchestrator may have done it: the figures here will tell.'],
    ] as const) {
        test(`says why after ${how}`, async ({ page, console }) => {
            await open(page, console, 'export');
            await page.route('**/api/workloads/export/cancel',
                route => (answer ? route.fulfill(answer) : route.abort()));
            await button(page, 'Cancel').click();
            await button(page, 'Cancel export').click();
            await expect(page.getByRole('alert')).toHaveText(words);
            await expect(button(page, 'Cancel')).not.toHaveAttribute('aria-disabled', 'true');
            await expect(button(page, 'Cancel')).toBeFocused();
        });
    }

    for (const command of ['swap', 'remove']) {
        test(`takes the focus to the heading after a ${command} while asking`,
            async ({ page, console }) => {
                await open(page, console, 'export');
                await button(page, 'Cancel').click();
                await expect(keep(page)).toBeFocused();
                console.tell(`${command} export`);
                await expect(keep(page)).toHaveCount(0);
                await expect(heading(page)).toBeFocused();
            });
    }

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
    test.use({ options: CONTROL });

    test('tells how', async ({ page, console }) => {
        await open(page, console, 'cleanup');
        await fact(page, 'Failed');
        await expect(note(page)).toHaveText(timed('disk full.*at <time>$'));
        // A Job that has ended offers one thing only.
        await expect(page.locator('aside section')).toHaveCount(2);
        await expect(settings(page)).toBeVisible();
        await expect(page.locator('aside button')).toHaveText(['Run again']);
        await open(page, console, 'nightly-report');
        await fact(page, 'Done');
        await expect(note(page)).toHaveText(timed('^Ran .+, done at <time>$'));
        await expect(page.locator('aside button')).toHaveText(['Run again']);
    });

    test('runs again one that ends before the next reading', async ({ page, console }) => {
        const report = () => api<{ workload_id: string; result: string | null }>(
            console, 'workloads/nightly-report');
        const first = await report();
        await open(page, console, 'nightly-report');
        const readings = await held(page, '**/api/workloads');
        await button(page, 'Run again').click();
        await expect.poll(async () => {
            const { workload_id, result } = await report();
            return workload_id !== first.workload_id && result;
        }).toBe('succeeded');
        await expect(button(page, 'Starting')).toBeVisible();
        readings();
        // Never seen running: the button is back all the same.
        await expect(button(page, 'Run again')).not.toHaveAttribute('aria-disabled', 'true');
        await fact(page, 'Done');
        await expect(page.getByRole('alert')).toHaveCount(0);
    });

    for (const [how, answer, words] of [
        ['refused', { json: { status: 'error', code: 409, error: 'The map is gone' },
            status: 409 }, 'The map is gone'],
        ['left without an answer', null,
            'No answer. The orchestrator may have done it: the figures here will tell.'],
    ] as const) {
        test(`says why when it is ${how}`, async ({ page, console }) => {
            await open(page, console, 'cleanup');
            await page.route('**/api/workloads/cleanup/run',
                route => (answer ? route.fulfill(answer) : route.abort()));
            await button(page, 'Run again').press('Enter');
            await expect(page.getByRole('alert')).toHaveText(words);
            await expect(button(page, 'Run again')).not.toHaveAttribute('aria-disabled', 'true');
            await expect(button(page, 'Run again')).toBeFocused();
        });
    }
});

test.describe('with a Job that never ran', () => {
    test.use({ options: { ...CONTROL, extras: ['manual'] } });

    test('says so and runs it', async ({ page, console }) => {
        await page.goto(console.url);
        const row = page.getByRole('link', { name: /on-demand/ });
        await expect(row).toContainText('Never run');
        await row.click();
        await fact(page, 'Never run');
        await expect(note(page)).toHaveText('');
        await expect(page.locator('aside button')).toHaveText(['Run']);
        await expect(runs(page)).toHaveCount(0);
        await button(page, 'Run').press('Enter');
        await fact(page, 'Done');
        await expect(runs(page)).toHaveCount(1);
        await expect(page.locator('aside button')).toHaveText(['Run again']);
        await expect(heading(page)).toBeFocused();
    });

    test('is on the Manifest page with its state', async ({ page, console }) => {
        await page.goto(`${console.url}/manifest`);
        await expect(page.getByRole('region', { name: 'Jobs' })).toContainText('Never run');
    });
});

/** Show the history as it will look `seconds` from now. */
async function later(page: Page, seconds: number) {
    await page.route('**/api/history*', async route => {
        const response = await route.fetch();
        const body = await response.json();
        body.data.now += seconds;
        await route.fulfill({ response, json: body });
    });
}

test('says that nothing ran in the range, until it holds a run', async ({ page, console }) => {
    await later(page, 30_000);
    await open(page, console, 'cleanup');
    const timeline = page.getByRole('region', { name: 'Runs over time' });
    for (const [range, words] of [['15 min', '15 minutes'], ['1 h', 'hour'], ['6 h', '6 hours']]) {
        await button(page, range!).click();
        await expect(timeline.getByText(`Nothing ran in the last ${words}`)).toBeVisible();
    }
    await button(page, '24 h').click();
    await expect(timeline.getByRole('button')).toHaveCount(1);
    await expect(timeline.getByText('Nothing ran')).toHaveCount(0);
});

test.describe('without control', () => {
    test.use({ options: { extras: ['export'] } });

    test('offers nothing and says why', async ({ page, console }) => {
        for (const name of ['collector', 'export', 'cleanup']) {
            await open(page, console, name);
            await expect(page.locator('aside')).toContainText(NO_CONTROL);
            await expect(page.locator('aside button')).toHaveCount(0);
        }
    });
});

for (const [commands, why] of [
    ['production', 'The orchestrator does not allow scale, cancel and run: add '
        + 'scale_workload, cancel_job and run_job to its command permissions, or use the '
        + 'development preset.'],
    ['commands,list_workloads,workload_status,ps,history,cancel_job',
        'The orchestrator does not allow scaling: add scale_workload to its command permissions.'],
] as const) {
    test.describe(`with the commands ${commands}`, () => {
        test.use({ options: { ...CONTROL, commands } });

        test('offers no scaling and says why', async ({ page, console }) => {
            await open(page, console, 'collector');
            await expect(scaleBox(page)).toContainText(why);
            await expect(page.locator('aside button')).toHaveCount(0);
            await expect(rows(page)).toHaveCount(3);
            // Refused statistics are said so, and nothing is assumed of them.
            const unmeasured = page.getByText('The orchestrator does not allow stats: add it to '
                + 'its command permissions to see processes, CPU and memory.');
            if (commands === 'production') await expect(unmeasured).toHaveCount(0);
            else {
                await expect(unmeasured).toBeVisible();
                await expect(rows(page).locator('td:nth-child(2)')).toHaveText(['', '', '']);
            }
            await expect(page.locator('[data-stale]')).toHaveCount(0);
            // Nor may it run a Job: cancelling one is another permission.
            await open(page, console, 'cleanup');
            await expect(again(page)).toContainText(commands === 'production' ? why
                : 'The orchestrator does not allow running a job: add run_job to its '
                    + 'command permissions.');
            await expect(page.locator('aside button')).toHaveCount(0);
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

    test('its whole name goes to the logs', async ({ page, console }) => {
        await page.goto(console.url);
        await page.locator('aside').getByRole('link', { name: /a\/b/ }).click();
        await page.getByRole('main').getByRole('link', { name: 'Logs', exact: true }).click();
        await expect(page.getByRole('combobox', { name: 'Workload' })).toHaveValue(ODD);
        const lines = page.getByRole('log').locator('li');
        await expect(lines.filter({ hasText: ODD }).first()).toBeVisible();
        await expect(lines.filter({ hasNotText: ODD })).toHaveCount(0);
    });
});

/** What had the shared name when each view transition of the page was ready. */
async function watchTransitions(page: Page) {
    await page.addInitScript(() => {
        const seen: string[] = [];
        Object.assign(window, { seen });
        const real = document.startViewTransition.bind(document);
        const named = () => [...document.querySelectorAll('h1, aside span, main a')]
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

test('the name pressed over the lines is the one that becomes the title', async (
    { page, console },
) => {
    const seen = await watchTransitions(page);
    await page.goto(console.url);
    const link = page.getByRole('region', { name: 'Runs over time' })
        .getByRole('link', { name: 'collector', exact: true });
    await link.click();
    await expect(heading(page)).toHaveText('collector');
    await expect.poll(seen).toEqual(['A>H1']);
    await expect.poll(() => sharedNames(page)).toBe(0);
    await page.getByRole('navigation').getByRole('link', { name: 'Overview' }).click();
    await expect.poll(seen).toEqual(['A>H1', 'H1>SPAN']);
    // Opened in another tab, the name stays here: the row pressed next takes its own.
    const [other] = await Promise.all([
        page.context().waitForEvent('page'), link.click({ modifiers: ['ControlOrMeta'] })]);
    await other.close();
    await page.locator('aside').getByRole('link').filter({ hasText: 'collector' }).click();
    await expect.poll(seen).toEqual(['A>H1', 'H1>SPAN', 'SPAN>H1']);
});

test.describe('with a history cut short', () => {
    test.use({ options: { historyMaxEvents: 20 } });

    test('says where it starts, and not that nothing ran', async ({ page, console }) => {
        // Enough events to push out those of the Job that failed at the start.
        for (const replicas of ['10', '1', '10', '1']) {
            await cli(console, 'scale', 'collector', replicas);
            await expect.poll(async () => (await api<{ ready: number }>(
                console, 'workloads/collector')).ready).toBe(Number(replicas));
        }
        await open(page, console, 'cleanup');
        const timeline = page.getByRole('region', { name: 'Runs over time' });
        const since = page.locator('main').getByText(timed('^History starts at <time>$'));
        await expect(since).toBeVisible();
        await expect(timeline.getByRole('button')).toHaveCount(0);
        await expect(timeline.getByText('Nothing ran')).toHaveCount(0);
        // Cut before the range: what ran in it is known.
        await later(page, 1000);
        await page.reload();
        await expect(timeline.getByText('Nothing ran in the last 15 minutes')).toBeVisible();
        await expect(since).toHaveCount(0);
    });
});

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

test.describe('with two Jobs that go on', () => {
    test.use({ options: { ...CONTROL, extras: ['export', 'import'] } });

    test('opens the other without the question of the first', async ({ page, console }) => {
        await open(page, console, 'export');
        await button(page, 'Cancel').click();
        await goTo(page, 'import');
        await expect(button(page, 'Keep it')).toHaveCount(0);
        await expect(button(page, 'Cancel')).toBeVisible();
    });
});

test.describe('with a very long name', () => {
    test.use({ options: { ...CONTROL, extras: ['long'] } });

    test('does not widen a phone, also while asking', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await open(page, console, 'e'.repeat(120));
        await button(page, 'Cancel').click();
        await expect(button(page, 'Keep it')).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    });
});

test.describe('with a name that reads like the address of another', () => {
    test.use({ options: { ...CONTROL, extras: ['percent'] } });

    test('each opens as itself', async ({ page, console }) => {
        const seen = await watchTransitions(page);
        await page.goto(console.url);
        for (const [name, count] of [['a%2Fb', 2], ['a/b', 1]] as const) {
            await page.locator('aside').getByRole('link')
                .filter({ has: page.getByText(name, { exact: true }) }).click();
            await expect(heading(page)).toHaveText(name);
            await expect(page).toHaveTitle(`${name} | PyOrchestrate`);
            await fact(page, `${count} of ${count} ready`);
            await page.reload();
            await expect(heading(page)).toHaveText(name);
            await page.getByRole('navigation').getByRole('link', { name: 'Overview' }).click();
            await expect(heading(page)).toHaveText('Overview');
        }
        await goTo(page, 'a%2Fb');
        expect((await seen()).filter(item => item.startsWith('aborted'))).toEqual([]);
    });

    test('an address that cannot be read is no workload', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/100%`);
        await expect(heading(page)).toHaveText('There is no workload called "100%"',
            { timeout: 20_000 });
    });
});

test.describe('with a token', () => {
    const auth = (token: string) => ['--allow-control', '--enable-auth', '--auth-token', token];
    test.use({ options: { server: auth('first') } });

    test('the field keeps the focus when the token changes under a control',
        async ({ page, console }) => {
            test.setTimeout(90_000);
            await page.goto(`${console.url}/workloads/collector`);
            const field = page.getByLabel('Token', { exact: true });
            await field.fill('first');
            await field.press('Enter');
            await more(page).focus();
            await console.restartServer(auth('second'));
            await expect(field).toBeVisible({ timeout: 40_000 });
            await page.waitForTimeout(500);
            await expect(field).toBeFocused();
        });
});

for (const width of [900, 390]) {
    test(`cuts no cell of the replicas but the name, at ${width} px`, async ({ page, console }) => {
        // The widest of each: not measured, days of uptime, a pid of six figures.
        await page.route('**/api/history*', async route => {
            const response = await route.fetch();
            const body = await response.json();
            // No runs: the uptime is what the orchestrator says of it.
            body.data.events = [];
            await route.fulfill({ response, json: body });
        });
        await page.route('**/api/orchestrator/stats', async route => {
            const response = await route.fetch();
            const body = await response.json();
            for (const agent of body.data.agents) {
                Object.assign(agent, {
                    pid: 123456, uptime: '2 d 14 h', cpu_percent: null, memory_mb: null,
                });
            }
            await route.fulfill({ response, json: body });
        });
        await page.setViewportSize({ width, height: 800 });
        await open(page, console, 'collector');
        await expect(rows(page).first().locator('td'))
            .toHaveText(['123456', '2 d 14 h', 'Not measured', 'Not measured']);
        const cut = await page.locator('th:not([scope=row]), td').evaluateAll(cells => cells
            .filter(cell => cell.scrollWidth > cell.clientWidth)
            .map(cell => cell.textContent));
        expect(cut).toEqual([]);
        expect(await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    });
}

test('a Deployment leads to its agent class from its settings', async ({ page, console }) => {
    await open(page, console, 'collector');
    const link = settings(page).getByRole('link', { name: 'Collector', exact: true });
    await expect(link).toBeVisible();
    // Once is enough.
    await expect(agent(page)).toHaveCount(0);
    await link.click();
    await expect(page).toHaveURL(`${console.url}/agents/__main__.Collector`);
    await expect(heading(page)).toHaveText('Collector');
    await expect(heading(page)).toBeFocused();
});

test('a Job leads to its agent class from its settings too', async ({ page, console }) => {
    await open(page, console, 'nightly-report');
    await expect(agent(page)).toHaveCount(0);
    await settings(page).getByRole('link', { name: 'Report', exact: true }).click();
    await expect(page).toHaveURL(`${console.url}/agents/__main__.Report`);
    await expect(heading(page)).toHaveText('Report');
});

test.describe('without the manifest extra', () => {
    test.use({ options: { withoutYaml: true } });

    test('a box has the agent alone', async ({ page, console }) => {
        await open(page, console, 'collector');
        await expect(agent(page).getByRole('link')).toContainText('Collector');
        await expect(settings(page)).toHaveCount(0);
        await open(page, console, 'nightly-report');
        const row = agent(page).getByRole('link');
        await expect(row).toContainText('Report');
        await expect(row).toContainText('Base, thread');
        await expect(row).toContainText('1 tip');
        await expect(settings(page)).toHaveCount(0);
    });
});

test.describe('where the classes cannot be read', () => {
    test.use({
        options: { commands: 'commands,ps,stats,history,list_workloads,get_manifest' },
    });

    test('the agent is only a name', async ({ page, console }) => {
        const answered = page.waitForResponse('**/api/agent-classes');
        await open(page, console, 'collector');
        expect((await answered).status()).toBe(403);
        await expect(settings(page).locator('dd').first()).toHaveText('Collector');
        await expect(settings(page).getByRole('link', { name: 'Collector' })).toHaveCount(0);
        await open(page, console, 'nightly-report');
        await expect(settings(page).locator('dd').first()).toHaveText('Report');
        await expect(agent(page)).toHaveCount(0);
    });
});
