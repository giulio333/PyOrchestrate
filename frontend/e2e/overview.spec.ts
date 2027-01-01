import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { said } from './said';
import { type Console, expect, test } from './server';
import { timed } from './times';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;

// The orchestrator is polled ever more slowly while it is away, up to 15 s.
const BACK = { timeout: 40_000 };

async function scale(console: Console, replicas: number) {
    await promisify(execFile)(PYTHON, ['-m', 'PyOrchestrate.cli', 'scale', 'collector',
        String(replicas), '--socket', console.engine.address], { cwd: ROOT });
}

async function cancel(console: Console, job: string) {
    await promisify(execFile)(PYTHON, ['-m', 'PyOrchestrate.cli', 'cancel', job,
        '--socket', console.engine.address], { cwd: ROOT });
}

const main = (page: Page) => page.locator('main');
const fact = (page: Page) => page.getByTestId('fact');
const note = (page: Page) => page.getByTestId('note');
const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const ringed = (page: Page) => heading(page).evaluate(h1 => h1.matches(':focus-visible'));
const timeline = (page: Page) => page.getByRole('region', { name: 'Runs over time' });
/** The row of a workload, and in it the link to its page. */
const row = (page: Page, workload: string) =>
    timeline(page).locator(`[data-workload="${workload}"]`);
const nameLink = (page: Page, workload: string) => row(page, workload).getByRole('link');
const section = (page: Page, title: string) => timeline(page).locator('section').filter({
    has: page.getByRole('heading', { name: new RegExp(`^${title} \\d+$`) }),
});
const lines = (page: Page, workload: string) =>
    timeline(page).getByRole('button', { name: new RegExp(`^${workload},`) });
const running = (page: Page, count: number, timeout = 5000) => expect.poll(
    () => said(fact(page)), { timeout }).toBe(`${count} agents running`);
const drawing = (page: Page) => page.getByRole('slider', { name: 'Agents over time' });
/** An engine that has just started has one moment, which is the first and the last. */
const severalMoments = (page: Page) =>
    expect(drawing(page)).not.toHaveAttribute('aria-valuemax', '0', { timeout: 10_000 });
const animations = (page: Page) => page.evaluate(() => document.getAnimations().length);

/** Wait for a line started a moment ago to show three pixels under the pointer. */
const shows = (line: Locator) => expect.poll(() => line.evaluate(element =>
    element.closest('[data-row]')!.getBoundingClientRect().right
    - element.getBoundingClientRect().left), { timeout: 10_000 }).toBeGreaterThan(3);

async function open(page: Page, url: string) {
    await page.goto(url);
    await running(page, 4, 20_000);
}

test('says it is connecting, then shows the data without moving it', async ({ page, console }) => {
    test.setTimeout(90_000);
    await console.stopEngine();
    await page.goto(console.url);
    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toHaveText('Connecting to the orchestrator');
    // What is wrong, once the first reading has failed.
    await expect(main(page).locator('p')).not.toBeEmpty(BACK);
    await console.startEngine();
    await expect(timeline(page)).toBeVisible(BACK);
    expect(await animations(page)).toBe(0);
});

test('tells what runs and what failed', async ({ page, console }) => {
    await open(page, console.url);
    await expect(page).toHaveTitle('Overview | PyOrchestrate');
    await expect(main(page)).toContainText(timed('cleanup failed at <time>'));
    await expect(row(page, 'collector')).toContainText('×3');
    await expect(row(page, 'collector')).toContainText('Ready');
    // The first revision is no news.
    await expect(row(page, 'collector')).not.toContainText('Revision');
    await expect(row(page, 'cleanup')).toContainText('Failed');
    await expect(row(page, 'cleanup')).toContainText('RuntimeError: disk full');
    await expect(row(page, 'cleanup')).toContainText(timed('Failed at <time>'));
    await expect(row(page, 'nightly-report')).toContainText('Done');
    // Each in one section alone, what needs attention first.
    await expect(timeline(page).getByRole('heading', { level: 2 }))
        .toHaveText(['Needs attention 1', 'Deployments 2', 'Jobs 1']);
    await expect(section(page, 'Needs attention').getByRole('link')).toHaveText(['cleanup']);
    await expect(section(page, 'Jobs').getByRole('link')).toHaveText(['nightly-report']);
    await expect.poll(() => said(main(page))).toContain('4 of 12 slots');
    const sums = main(page).getByRole('listitem');
    // Nothing waits for a slot.
    await expect(sums).toHaveCount(3);
    expect(await said(sums.nth(1))).toBe('1 failure');
    await expect(page.getByRole('banner'))
        .toContainText(console.engine.address.replace('tcp://', ''));
});

test.describe('with a Deployment that keeps failing', () => {
    test.use({ options: { extras: ['lookup'] } });

    test('says so also while its replica is up', async ({ page, console }) => {
        await page.goto(console.url);
        const lookup = section(page, 'Needs attention').locator('[data-workload="lookup"]');
        // Up again after the second failure: before, the row said Ready.
        await expect(lookup.filter({ has: page.getByLabel('1 of 1 ready') })
            .filter({ hasText: 'Failing' })).toBeVisible({ timeout: 30_000 });
        await expect(lookup).toContainText('ConnectionError: database lost');
        await expect(lookup).toContainText(/\d+ failures (since|at) /);
        await expect(note(page)).toHaveText('2 workloads need attention: cleanup, lookup');
        await page.goto(`${console.url}/map`);
        await expect(page.getByRole('link', { name: 'Deployment lookup' })).toContainText('×1 Failing');
        await page.goto(console.url);
        await note(page).getByRole('link', { name: 'lookup' }).click();
        await expect(heading(page)).toHaveText('lookup');
    });
});

test('the headline tells the run under the pointer or the focus', async ({ page, console }) => {
    await open(page, console.url);
    const before = await note(page).textContent();
    const line = lines(page, 'collector').first();
    await shows(line);
    await line.hover({ force: true, position: { x: 1, y: 3 } });
    await expect(fact(page)).toHaveText('collector');
    await expect(note(page)).toHaveText(timed('^Revision 1, running since <time>$'));
    await expect(note(page)).not.toHaveAttribute('role');
    await page.mouse.move(0, 0);
    await expect(note(page)).toHaveText(before!);
    await expect(note(page)).toHaveAttribute('role', 'status');
    await lines(page, 'cleanup').focus();
    await expect(fact(page)).toHaveText('cleanup');
    await expect(note(page)).toHaveText(timed('^Failed at <time>, .*disk full'));
    await page.getByRole('link', { name: 'History' }).focus();
    await running(page, 4);
});

test('the title tells the moment under the pointer, and nothing moves', async ({ page, console }) => {
    await open(page, console.url);
    const before = await note(page).textContent();
    const top = async () => (await timeline(page).boundingBox())!.y;
    const place = await top();
    const box = (await drawing(page).boundingBox())!;
    await page.mouse.move(box.x + box.width - 1, box.y + 20);
    await expect(fact(page)).toHaveText(timed('^4 agents at <time>$'));
    await expect(note(page)).not.toHaveAttribute('role');
    expect(await top()).toBe(place);
    // From one end to the other everything has started.
    await page.mouse.move(box.x + 1, box.y + 20);
    await expect(note(page)).toHaveText(/started/);
    expect(await top()).toBe(place);
    await page.mouse.move(0, 0);
    await running(page, 4);
    await expect(note(page)).toHaveText(before!);
});

test('the arrows walk the moments, from a single stop of Tab', async ({ page, console }) => {
    await open(page, console.url);
    await severalMoments(page);
    await note(page).getByRole('link', { name: 'cleanup' }).focus();
    await page.keyboard.press('Tab');
    await expect(drawing(page)).toBeFocused();
    await expect(fact(page)).toHaveText(timed('^4 agents at <time>$'));
    await page.keyboard.press('Home');
    await expect(drawing(page)).toHaveAttribute('aria-valuenow', '0');
    await expect(note(page)).toHaveText(/started/);
    // A screen reader is told what the title says.
    expect(await main(page).evaluate(element => {
        const words = (id: string) => element.querySelector(`[data-testid="${id}"]`)!.textContent;
        return element.querySelector('[role="slider"]')!.getAttribute('aria-valuetext')
            === `${words('fact')}. ${words('note')}`;
    })).toBe(true);
    await page.keyboard.press('ArrowLeft');
    await expect(drawing(page)).toHaveAttribute('aria-valuenow', '0');
    await page.keyboard.press('ArrowRight');
    await expect(drawing(page)).not.toHaveAttribute('aria-valuenow', '0');
    await page.keyboard.press('End');
    await expect(fact(page)).toHaveText(timed('^4 agents at <time>$'));
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: '15 min' })).toBeFocused();
    await running(page, 4);
});

test.describe('on a phone', () => {
    test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

    test('a finger that goes along the drawing reads it, until it is lifted', async ({ page, console }) => {
        await open(page, console.url);
        await severalMoments(page);
        const box = (await drawing(page).boundingBox())!;
        const touch = await page.context().newCDPSession(page);
        const at = (type: string, part?: number) => touch.send('Input.dispatchTouchEvent', {
            type: type as 'touchStart',
            touchPoints: part === undefined ? [] : [{ x: box.x + box.width * part, y: box.y + 40 }],
        });
        await at('touchStart', 0.02);
        await expect(note(page)).toHaveText(/started/);
        await expect(drawing(page)).toHaveAttribute('aria-valuenow', '0');
        for (const part of [0.2, 0.5, 0.8, 1]) await at('touchMove', part);
        await expect(fact(page)).toHaveText(timed('^4 agents at <time>$'));
        await expect(drawing(page)).not.toHaveAttribute('aria-valuenow', '0');
        await at('touchEnd');
        await running(page, 4);
    });
});

test('a moment that goes out of the range is no longer told', async ({ page, console }) => {
    await open(page, console.url);
    const box = (await drawing(page).boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + 20);
    await expect(fact(page)).toHaveText(timed('agents? at <time>$'));
    await rewrite(page, 'history', data => { data.now += 1000; });
    await running(page, 4);
});

test('the drawing is beside the title, and under it in a narrow window', async ({ page, console }) => {
    await open(page, console.url);
    for (const [width, beside] of [[1440, true], [1000, true], [800, true], [390, false]] as const) {
        await page.setViewportSize({ width, height: 844 });
        await expect.poll(async () => {
            const title = (await heading(page).boundingBox())!;
            const told = (await note(page).boundingBox())!;
            const drawn = (await drawing(page).boundingBox())!;
            return [drawn.y < told.y && drawn.x > title.x + title.width, drawn.y > told.y + told.height];
        }, `at ${width} px`).toEqual([beside, !beside]);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    }
});

test('the range is chosen beside the times, and stays in sight with them', async ({ page, console }) => {
    await page.setViewportSize({ width: 1440, height: 300 });
    await open(page, console.url);
    const choice = page.getByRole('group', { name: 'Time range' });
    const axis = timeline(page).locator('[data-axis]');
    const middles = async () => {
        const boxes = [(await choice.boundingBox())!, (await axis.boundingBox())!];
        return Math.abs(boxes[0]!.y + boxes[0]!.height / 2 - boxes[1]!.y - boxes[1]!.height / 2);
    };
    expect(await middles()).toBeLessThan(2);
    await nameLink(page, 'nightly-report').scrollIntoViewIfNeeded();
    await expect(choice).toBeInViewport({ ratio: 1 });
    expect(await middles()).toBeLessThan(2);
    // It answers there too, over the rows that go by under it.
    await choice.getByRole('button', { name: '1 h' }).click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
    await page.setViewportSize({ width: 999, height: 844 });
    await expect.poll(async () => (await choice.boundingBox())!.y + 36)
        .toBeLessThanOrEqual((await axis.boundingBox())!.y);
});

test('follows a scale made from the command line', async ({ page, console }) => {
    await open(page, console.url);
    await expect(lines(page, 'collector')).toHaveCount(3);
    await scale(console, 5);
    await running(page, 6);
    await expect(lines(page, 'collector')).toHaveCount(5);
    await expect(row(page, 'collector')).toContainText('×5');
});

test('keeps the last data when the orchestrator stops', async ({ page, console }) => {
    test.setTimeout(120_000);
    await open(page, console.url);
    await scale(console, 5);
    await running(page, 6);
    await console.stopEngine();
    const notice = page.getByRole('status').filter({ hasText: 'not answering' });
    await expect(notice).toContainText(timed('from <time>'), BACK);
    await expect(page.getByRole('banner')).toContainText('Not answering');
    await expect(lines(page, 'collector')).toHaveCount(5);
    const dimmed = page.locator('[data-stale]');
    await expect(dimmed).toHaveCSS('opacity', '0.6');
    await console.startEngine();
    await running(page, 4, 40_000);
    await expect(notice).toBeHidden();
    await expect(dimmed).toHaveCount(0);
    // Nothing of the orchestrator of before is left.
    await expect(timeline(page).locator('[data-row]').getByRole('button')).toHaveCount(6);
});

test.describe('with a token', () => {
    const auth = (token: string) => ['--enable-auth', '--auth-token', token];
    test.use({ options: { server: auth('first') } });

    test('asks for it, and again when it changes', async ({ page, console }) => {
        test.setTimeout(90_000);
        await page.goto(console.url);
        const field = page.getByLabel('Token', { exact: true });
        const send = async (token: string) => {
            await field.fill(token);
            await field.press('Enter');
        };
        await expect(page.getByRole('heading', { level: 1 }))
            .toHaveText('This console asks for its token');
        await expect(field).toBeFocused();
        await expect(field).toHaveAttribute('type', 'password');
        await send('wrong');
        await expect(field).toHaveAccessibleDescription('This token is not accepted');
        await expect(field).toBeFocused();
        await send('first');
        await running(page, 4, 20_000);
        await expect(heading(page)).toBeFocused();
        expect(page.url()).toBe(`${console.url}/`);
        const stored = () => page.evaluate(
            () => JSON.stringify([localStorage, sessionStorage, document.cookie]));
        expect(await stored()).not.toContain('first');
        await console.restartServer(auth('second'));
        await expect(field).toBeVisible(BACK);
        await expect(page.getByText('This token is not accepted')).toBeHidden();
        await expect(timeline(page)).toBeHidden();
        await send('second');
        await running(page, 4, 20_000);
    });
});

test.describe('without workloads', () => {
    test.use({ options: { empty: true } });

    test('says so, and how one appears', async ({ page, console }) => {
        await page.goto(console.url);
        await expect(fact(page)).toHaveText('No workloads yet');
        await expect(main(page).getByRole('link', { name: 'Manifest' }))
            .toHaveAttribute('href', '/manifest');
        await expect(timeline(page)).toHaveCount(0);
        await expect(page.getByRole('heading', { level: 2 })).toHaveCount(0);
        await expect(drawing(page)).toHaveCount(0);
    });
});

test.describe('with a short history', () => {
    test.use({ options: { historyMaxEvents: 20 } });

    test('says when it starts', async ({ page, console }) => {
        await scale(console, 8);
        await scale(console, 3);
        await open(page, console.url);
        await expect(main(page)).toContainText(timed('History starts at <time>'));
    });
});

test.describe('in another zone, with a clock three hours ahead', () => {
    test.use({ timezoneId: 'Asia/Kolkata' });

    test('the lines reach now and none goes past it', async ({ page, console }) => {
        await page.addInitScript(() => {
            const Real = Date;
            const ahead = () => Real.now() + 3 * 3600_000;
            globalThis.Date = class extends Real {
                constructor(...args: unknown[]) {
                    if (args.length) super(...(args as [number]));
                    else super(ahead());
                }
                static now() { return ahead(); }
            } as DateConstructor;
        });
        await open(page, console.url);
        const places = await timeline(page).locator('[data-row]').evaluateAll(rows =>
            rows.map(row => {
                const { left, right, width } = row.getBoundingClientRect();
                const run = row.querySelector('button')!.getBoundingClientRect();
                const at = (x: number) => (x - left) / width;
                return {
                    start: at(run.left), end: at(run.right), open: at(right),
                    live: !row.querySelector('button')!.dataset.outcome,
                };
            }));
        expect(places).toHaveLength(6);
        for (const place of places) {
            expect(place.start).toBeGreaterThan(0.9);
            expect(place.start).toBeLessThanOrEqual(1);
            if (place.live) expect(place.end).toBeGreaterThan(1);
            else expect(place.end).toBeLessThanOrEqual(1);
        }
    });
});

test('keeps the range in the address, without adding to the history', async ({ page, console }) => {
    await open(page, `${console.url}/?range=nonsense`);
    const choice = page.getByRole('group', { name: 'Time range' });
    const pressed = choice.getByRole('button', { pressed: true });
    await expect(pressed).toHaveText('15 min');
    const entries = await page.evaluate(() => history.length);
    await choice.getByRole('button', { name: '1 h' }).click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
    expect(await page.evaluate(() => history.length)).toBe(entries);
    await page.reload();
    await expect(pressed).toHaveText('1 h');
});

test('the search finds workloads and agents', async ({ page, console }) => {
    await open(page, console.url);
    const box = page.getByRole('combobox', { name: 'Search' });
    const options = page.getByRole('listbox').getByRole('option');
    await box.fill('CLEAN');
    await expect(options).toHaveText(['cleanup']);
    await box.press('Escape');
    await expect(options).toHaveCount(0);
    await box.fill('zzz');
    await expect(page.getByText('Nothing matches "zzz"')).toBeVisible();
    await page.getByRole('heading', { level: 1 }).click();
    await expect(page.getByText('Nothing matches "zzz"')).toBeHidden();
    await box.fill('collector-');
    await box.press('ArrowDown');
    await box.press('ArrowDown');
    await expect(options.nth(1)).toHaveAttribute('aria-selected', 'true');
    await expect(box).toHaveAttribute(
        'aria-activedescendant', (await options.nth(1).getAttribute('id'))!);
    await box.press('Enter');
    await expect(page).toHaveURL(`${console.url}/workloads/collector`);
    await expect(box).toHaveValue('');
    await expect(heading(page)).toBeFocused();
    expect(await ringed(page)).toBe(true);
    await expect(page).toHaveTitle('collector | PyOrchestrate');
    await box.fill('publ');
    await options.first().click();
    await expect(page).toHaveURL(`${console.url}/workloads/publisher`);
    await expect(heading(page)).toBeFocused();
    expect(await ringed(page)).toBe(false);
});

// In Safari a click gives the focus to no link: the one moved to the heading starts from
// nothing, and a browser left to itself draws its ring.
test('rings the heading for the keyboard only, also where a click gives no focus', async ({
    page, console,
}) => {
    await page.addInitScript(() => addEventListener(
        'mousedown', event => event.preventDefault(), true));
    await open(page, console.url);
    const link = (name: string) => page.getByRole('navigation').getByRole('link', { name });
    // By its name: the heading of the page that is going has the focus until it goes.
    const arrived = (name: string) => expect(
        page.getByRole('heading', { level: 1, name })).toBeFocused();
    await link('Agents').click();
    await arrived('Agents');
    expect(await ringed(page)).toBe(false);
    await link('History').press('Enter');
    await arrived('History');
    expect(await ringed(page)).toBe(true);
    await link('Overview').click();
    await arrived('Overview');
    expect(await ringed(page)).toBe(false);
    // A shortcut of the browser is not a use of the keys in the page.
    await page.keyboard.press('Alt+Shift');
    await page.goBack();
    await arrived('History');
    expect(await ringed(page)).toBe(false);
});

/** What the tests change of the data of an answer. */
interface Payload {
    agents: { agent_name: string }[];
    workloads: { name: string }[];
    events: { data: { workload?: string; [name: string]: unknown } | null }[];
    now: number;
}

/** Answer /api/ path with what `change` makes of the answer of the server. */
async function rewrite(page: Page, path: string, change: (data: Payload) => void) {
    await page.route(`**/api/${path}*`, async route => {
        const response = await route.fetch();
        const body = await response.json();
        change(body.data);
        await route.fulfill({ response, json: body });
    });
}

test('the marked option stays marked when the list changes', async ({ page, console }) => {
    await open(page, console.url);
    const box = page.getByRole('combobox', { name: 'Search' });
    await box.fill('collector-');
    const marked = page.getByRole('listbox').getByRole('option', { selected: true });
    await box.press('ArrowDown');
    await box.press('ArrowDown');
    const name = (await marked.textContent())!;
    const first = (await page.getByRole('listbox').getByRole('option').first().textContent())!;
    await rewrite(page, 'agents', data => {
        data.agents = data.agents.filter(agent => agent.agent_name !== first);
    });
    await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(1);
    await expect(marked).toHaveText(name);
});

test('reading a run does not move what is below', async ({ page, console }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const long = 'cleanup-of-everything-that-was-left-behind-in-the-night';
    await rewrite(page, 'workloads', data => {
        for (const item of data.workloads) if (item.name === 'cleanup') item.name = long;
    });
    await rewrite(page, 'history', data => {
        for (const event of data.events) {
            if (event.data?.workload === 'cleanup') event.data.workload = long;
        }
    });
    await open(page, console.url);
    const top = async () => (await timeline(page).boundingBox())!.y;
    const before = await top();
    await expect(note(page)).toContainText(long);
    await lines(page, 'collector').first().focus();
    await expect(fact(page)).toHaveText('collector');
    expect(await top()).toBe(before);
    await lines(page, long).focus();
    await expect(fact(page)).toHaveText(long);
    await expect(fact(page)).toHaveAttribute('title', long);
    expect(await top()).toBe(before);
});

for (const [kind, status] of [['refused', 403], ['failed', 500]] as const) {
    test(`an answer that is ${kind} keeps the address`, async ({ page, console }) => {
        await open(page, console.url);
        await page.route('**/api/history*', route => route.fulfill(
            { status, json: { detail: 'history is not allowed' } }));
        const banner = page.getByRole('banner');
        await expect(page.getByRole('status').filter({ hasText: 'history is not allowed' }))
            .toContainText(timed('from <time>'));
        await expect(banner).toContainText(console.engine.address.replace('tcp://', ''));
        await expect(banner).not.toContainText('Not answering');
        await expect(page.locator('[data-stale]')).toBeVisible();
        await expect(lines(page, 'collector')).toHaveCount(3);
    });
}

test('a run that is being read ends', async ({ page, console }) => {
    await open(page, console.url);
    // The newest replica is the one a scale down stops.
    await lines(page, 'collector').last().focus();
    await expect(note(page)).toHaveText(/running since/);
    await scale(console, 2);
    await expect(note(page)).toHaveText(timed('^Revision 1, stopped at <time>$'));
    await expect(fact(page)).toHaveText('collector');
});

test('a run that is being read leaves the drawing', async ({ page, console }) => {
    await open(page, console.url);
    await shows(lines(page, 'cleanup'));
    const box = (await lines(page, 'cleanup').boundingBox())!;
    await page.mouse.move(box.x + 1, box.y + box.height / 2);
    await expect(fact(page)).toHaveText('cleanup');
    // A quarter of an hour later what has ended is out of the range.
    await rewrite(page, 'history', data => { data.now += 1000; });
    await expect(lines(page, 'cleanup')).toHaveCount(0);
    await running(page, 4);
});

test('says that nothing ran, where no run is left to draw', async ({ page, console }) => {
    await rewrite(page, 'agents', data => { data.agents = []; });
    await rewrite(page, 'history', data => { data.events = []; });
    await page.goto(console.url);
    await expect(timeline(page).getByText('Nothing ran in the last 15 minutes'))
        .toBeVisible({ timeout: 20_000 });
    await expect(main(page).getByRole('listitem').filter({ hasText: 'No failures' })).toBeVisible();
    await expect(drawing(page).locator('path').last()).toHaveAttribute('d', /^M0 100 C[\d. ]+ 100 100$/);
});

test('the lines go under the name in a narrow window, and nothing scrolls sideways', async (
    { page, console },
) => {
    await open(page, console.url);
    const places = async () => {
        const name = (await nameLink(page, 'collector').boundingBox())!;
        const line = (await lines(page, 'collector').first().boundingBox())!;
        return { under: line.y > name.y + name.height, beside: line.x > name.x + name.width };
    };
    for (const [width, under] of [[390, true], [899, true], [900, false], [1440, false]] as const) {
        await page.setViewportSize({ width, height: 844 });
        await expect.poll(async () => (await places()).under, `at ${width} px`).toBe(under);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    }
    expect((await places()).beside).toBe(true);
});

test('the times stay in sight, over the rows', async ({ page, console }) => {
    await page.setViewportSize({ width: 1000, height: 300 });
    await open(page, console.url);
    await nameLink(page, 'nightly-report').scrollIntoViewIfNeeded();
    const axis = timeline(page).locator('[data-axis]');
    await expect(axis).toBeInViewport();
    const track = (await row(page, 'collector').locator('[data-row]').first().boundingBox())!;
    const times = (await axis.boundingBox())!;
    expect(Math.abs(times.x - track.x)).toBeLessThan(1);
});

test('a workload that fails goes to the top with the focus it had', async ({ page, console }) => {
    await open(page, console.url);
    await nameLink(page, 'publisher').focus();
    await rewrite(page, 'workloads', data => {
        for (const item of data.workloads) {
            if (item.name === 'publisher') Object.assign(item, { ready: 0, available: 0 });
        }
    });
    const { data: before } = await (await page.request.get(`${console.url}/api/history`)).json();
    const started = (before as Payload).events
        .find(event => event.data?.workload === 'publisher')!;
    await rewrite(page, 'history', data => {
        const more = { seq: 1_000_000, event_name: 'agent_terminated', t_wall: data.now - 1 };
        data.events.push({
            ...started, ...more, data: { ...started.data, outcome: 'failed', reason: 'boom' },
        });
    });
    const failing = section(page, 'Needs attention').locator('[data-workload="publisher"]');
    await expect(failing).toContainText('boom');
    await expect(failing.getByRole('link')).toBeFocused();
});

test('asks nothing while the tab is hidden', async ({ page, console }) => {
    await open(page, console.url);
    let asked = 0;
    page.on('request', request => { if (request.url().includes('/api/')) asked += 1; });
    const show = (hidden: boolean) => page.evaluate(value => {
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
        Object.defineProperty(document, 'visibilityState',
            { configurable: true, get: () => (value ? 'hidden' : 'visible') });
        document.dispatchEvent(new Event('visibilitychange', { bubbles: true }));
    }, hidden);
    await show(true);
    await page.waitForTimeout(500);
    asked = 0;
    await page.waitForTimeout(5000);
    expect(asked).toBe(0);
    await show(false);
    await expect.poll(() => asked).toBeGreaterThan(0);
});

const underline = (locator: Locator) => expect(locator).toHaveCSS('text-decoration-line', 'underline');
const plain = (locator: Locator) => expect(locator).toHaveCSS('text-decoration-line', 'none');

test('a row underlines its name under the pointer and the focus', async ({ page, console }) => {
    await open(page, console.url);
    const name = nameLink(page, 'collector');
    await plain(name);
    // Far from the name: the whole row answers, and opens the page.
    const state = (await row(page, 'collector').getByText('Ready').boundingBox())!;
    await page.mouse.move(state.x + 5, state.y + 5);
    await underline(name);
    await page.mouse.move(0, 0);
    await plain(name);
    await page.getByRole('combobox', { name: 'Search' }).focus();
    for (let i = 0; i < 40; i += 1) {
        await page.keyboard.press('Tab');
        if (await name.evaluate(element => element === document.activeElement)) break;
    }
    await expect(name).toBeFocused();
    await underline(name);
    await page.mouse.click(state.x + 5, state.y + 5);
    await expect(page).toHaveURL(`${console.url}/workloads/collector`);
});

test('the name comes before the lines, with a Tab stop of its own', async ({ page, console }) => {
    await open(page, console.url);
    const link = nameLink(page, 'collector');
    await expect(link).toHaveAttribute('href', '/workloads/collector');
    await plain(link);
    await link.hover();
    await underline(link);
    await page.mouse.move(0, 0);
    // Reading a run ends on the way to the name.
    await lines(page, 'collector').first().focus();
    await expect(fact(page)).toHaveText('collector');
    await page.keyboard.press('Shift+Tab');
    await expect(link).toBeFocused();
    await underline(link);
    await running(page, 4);
    for (const i of [0, 1, 2]) {
        await page.keyboard.press('Tab');
        await expect(lines(page, 'collector').nth(i)).toBeFocused();
    }
    await link.focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(`${console.url}/workloads/collector`);
    await expect(heading(page)).toBeFocused();
    await expect(timeline(page).getByText('Runs', { exact: true })).toBeVisible();
    await expect(timeline(page).getByRole('link')).toHaveCount(0);
});

test('the name of a workload that is gone is plain, and the focus stays in its row',
    async ({ page, console }) => {
        await open(page, console.url);
        await nameLink(page, 'publisher').focus();
        console.tell('remove publisher');
        await expect(nameLink(page, 'publisher')).toHaveCount(0);
        await expect(timeline(page).getByText('publisher', { exact: true })).toBeVisible();
        await expect(lines(page, 'publisher')).toBeFocused();
    });

test.describe('with many jobs that have ended', () => {
    test.use({ options: { extras: ['export', 'done'] } });

    test('folds the older ones, never a recent failure', async ({ page, console }) => {
        await page.goto(console.url);
        const jobs = section(page, 'Jobs');
        const shown = jobs.locator('a:visible');
        // The one that runs and the five that ended last; the failure is over them.
        await expect(shown).toHaveCount(6, { timeout: 20_000 });
        await expect(shown.first()).toHaveText('export');
        await expect(section(page, 'Needs attention').getByRole('link')).toHaveText(['cleanup']);
        const older = jobs.locator('details');
        await expect(older).not.toHaveAttribute('open');
        await older.getByText('2 older jobs', { exact: true }).click();
        await expect(shown).toHaveCount(8);
        await expect(older.locator('a').last()).toContainText('nightly-report');
        // The readings that follow leave it open.
        await page.waitForTimeout(2500);
        await expect(older).toHaveAttribute('open', '');
    });

    test('keeps the focus on a row that is folded, and opens what holds it', async (
        { page, console },
    ) => {
        await page.goto(console.url);
        const older = timeline(page).locator('details');
        await nameLink(page, 'done-2').focus({ timeout: 20_000 });
        await expect(older).not.toHaveAttribute('open');
        // One more end among the five that are shown: done-2 is the sixth now.
        await cancel(console, 'export');
        await expect(older.getByRole('link', { name: /done-2/ })).toBeFocused();
        await expect(older).toHaveAttribute('open', '');
    });
});

test('remembers the range where there is no timeline', async ({ page, console }) => {
    await open(page, `${console.url}/?range=1h`);
    const nav = page.getByRole('navigation');
    const home = nav.getByRole('link', { name: 'Overview' });
    await nav.getByRole('link', { name: 'History' }).click();
    await expect(page).toHaveURL(`${console.url}/history`);
    // The focus the heading takes would close the search.
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    const search = page.getByRole('combobox', { name: 'Search' });
    await search.fill('publisher');
    await page.getByRole('listbox').getByRole('option', { name: 'publisher' }).click();
    await expect(page).toHaveURL(`${console.url}/workloads/publisher?range=1h`);
    await nav.getByRole('link', { name: 'History' }).click();
    await home.click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
    // The default chosen is remembered as any other.
    await page.getByRole('button', { name: '15 min', exact: true }).click();
    await nav.getByRole('link', { name: 'History' }).click();
    await expect(home).toHaveAttribute('href', '/');
});

test('takes the range of the address over the one it remembers', async ({ page, console }) => {
    await open(page, `${console.url}/?range=1h`);
    const home = page.getByRole('navigation').getByRole('link', { name: 'Overview' });
    await page.goto(`${console.url}/history?range=6h`);
    await expect(home).toHaveAttribute('href', '/?range=6h');
});

test('keeps the range between the Overview and a workload', async ({ page, console }) => {
    await open(page, `${console.url}/?range=1h`);
    const home = page.getByRole('navigation').getByRole('link', { name: 'Overview' });
    await nameLink(page, 'collector').click();
    await expect(page).toHaveURL(`${console.url}/workloads/collector?range=1h`);
    await home.click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
    await nameLink(page, 'collector').click();
    await expect(page).toHaveURL(`${console.url}/workloads/collector?range=1h`);
    await page.getByRole('link', { name: 'PyOrchestrate, overview' }).click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
    // The focus moves with the page, and would close a list opened before.
    await expect(heading(page)).toBeFocused();
    const search = page.getByRole('combobox', { name: 'Search' });
    await search.fill('publisher');
    await page.getByRole('listbox').getByRole('option', { name: 'publisher' }).click();
    await expect(page).toHaveURL(`${console.url}/workloads/publisher?range=1h`);
    await expect(heading(page)).toBeFocused();
    // The page already open: the focus goes to its heading, range or not.
    await search.fill('publisher');
    await page.getByRole('listbox').getByRole('option', { name: 'publisher' }).click();
    await expect(heading(page)).toBeFocused();
    await page.goto(`${console.url}/workloads/ghost?range=6h`);
    await main(page).getByRole('link', { name: 'Overview' }).click();
    await expect(page).toHaveURL(`${console.url}/?range=6h`);
    // The default is not written.
    await page.getByRole('button', { name: '15 min', exact: true }).click();
    await nameLink(page, 'collector').click();
    await expect(page).toHaveURL(`${console.url}/workloads/collector`);
});
