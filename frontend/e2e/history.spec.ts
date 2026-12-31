import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { applyElsewhere, EXAMPLE } from './manifest-page';
import { said as words } from './said';
import { type Console, expect, test } from './server';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;

async function scale(console: Console, replicas: number) {
    await promisify(execFile)(PYTHON, ['-m', 'PyOrchestrate.cli', 'scale', 'collector',
        String(replicas), '--socket', console.engine.address], { cwd: ROOT });
}

interface Told {
    seq: number;
    t_wall: number;
    event_name: string;
    agent: string | null;
    severity: string;
    data: Record<string, string> | null;
    category?: string;
}

interface History {
    events: Told[];
    now: number;
    capacity_info: { stores: { __default__: Record<string, number> } };
}

/** Answer /api/history with what `change` makes of the answer of the server. */
async function rewrite(page: Page, change: (data: History, first: boolean) => void) {
    await page.route('**/api/history*', async route => {
        const response = await route.fetch();
        const body = await response.json();
        change(body.data, !route.request().url().includes('after_seq'));
        await route.fulfill({ response, json: body });
    });
}

const told = (seq: number, t_wall: number, event_name: string, agent: string | null): Told => (
    { seq, t_wall, event_name, agent, severity: 'INFO', data: null });

/** `count` events of an agent in the first answer, and nothing of the server. */
const only = (page: Page, count: number, name = 'agent_ready') => rewrite(page, (data, first) => {
    data.events = first
        ? Array.from({ length: count }, (_, i) => told(i + 1, data.now - count + i, name, `a${i + 1}`))
        : [];
});

/** An event of a replica of `workload`, one of those that have a sentence. */
const replica = (
    seq: number, t_wall: number, workload: string, event_name = 'agent_registered',
): Told => ({
    ...told(seq, t_wall, event_name, `${workload}-${seq}.`),
    data: { workload, workload_type: 'deployment' },
});

const list = (page: Page) => page.getByTestId('events');
const items = (page: Page) => list(page).locator('li[data-seq]');
const rows = (page: Page) => list(page).locator('li[data-seq] > button');
/** The events listed under a joined row that is open. */
const parts = (page: Page) => list(page).locator('li[data-part] > button');
const row = (page: Page, text: string | RegExp) => rows(page).filter({ hasText: text });
const item = (page: Page, text: string) => items(page).filter(
    { has: page.locator('button', { hasText: text }) });
const types = (page: Page) => page.getByRole('group', { name: 'Type' }).getByRole('button');
const type = (page: Page, name: string) => types(page).filter(
    { hasText: new RegExp(`^${name}\\d+$`) });
const agent = (page: Page) => page.getByRole('textbox', { name: 'Agent' });
const workload = (page: Page) => page.getByRole('textbox', { name: 'Workload' });
const view = (page: Page, name: string) =>
    page.getByRole('group', { name: 'View' }).getByRole('button', { name });
/** What the types are in on a narrow page. */
const fold = (page: Page) => page.locator('summary');
const days = (page: Page) => list(page).getByRole('heading', { level: 2 });
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const note = (page: Page) => page.getByTestId('note');
/** What is announced of the filters. */
const said = (page: Page) => page.getByTestId('said');
const agentsOfRows = (page: Page) => rows(page).locator('> span:first-of-type')
    .allTextContents().then(found => [...new Set(found)]);
const lost = (page: Page) => page.getByText('The orchestrator is not answering');
const scrolled = (page: Page) => page.evaluate(() => scrollY);
const y = async (locator: Locator) => (await locator.boundingBox())!.y;
const entries = (page: Page) => page.evaluate(() => history.length);

/** What a screen reader is told of the headline: the rolling figures are left out. */
const fact = (page: Page) => page.getByTestId('fact').evaluate(element => {
    const copy = element.cloneNode(true) as Element;
    copy.querySelectorAll('[aria-hidden="true"]').forEach(hidden => hidden.remove());
    return copy.textContent!.replace(/\s+/g, ' ').trim();
});
const held = async (page: Page) => Number((await fact(page)).split(' ')[0]);

async function visit(page: Page, console: Console, search = '') {
    await page.goto(`${console.url}/history${search}`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('History', { timeout: 20_000 });
}

/** Every event, as it was recorded. */
async function open(page: Page, console: Console, search = '?view=all') {
    await visit(page, console, search);
    await expect(types(page).first()).toBeVisible({ timeout: 20_000 });
}

/** What happened, in sentences. */
async function openTold(page: Page, console: Console, search = '') {
    await visit(page, console, search);
    await expect(rows(page).first()).toBeVisible({ timeout: 20_000 });
}

/** The rows that have moved from now on. */
async function watchMoves(page: Page) {
    await page.evaluate(() => {
        document.body.dataset.moves = '0';
        document.addEventListener('transitionrun', event => {
            if (event.propertyName !== 'height') return;
            document.body.dataset.moves = String(Number(document.body.dataset.moves) + 1);
        });
    });
    return () => page.evaluate(() => Number(document.body.dataset.moves));
}

test('lists what was recorded, the newest on top', async ({ page, console }) => {
    await open(page, console);
    await expect(note(page)).toHaveText(/^Since \d\d:\d\d$/);
    const count = await held(page);
    await expect(rows(page)).toHaveCount(count);
    await expect(rows(page).last()).toContainText('INIT');
    await expect(rows(page).last().locator('time')).toHaveText(/^\d\d:\d\d:\d\d$/);
    const failed = row(page, 'cleanup failed');
    await expect(failed).toContainText('disk full');
    await expect(failed).toContainText('agent_terminated');
    await expect(failed).toHaveAttribute('title', /cleanup failed.*disk full/);
    await expect(failed).toHaveAttribute('aria-expanded', 'false');
    await expect(row(page, 'agent_error').locator('svg')).toHaveCount(1);
    await expect(row(page, 'INIT').locator('svg')).toHaveCount(0);
    // The numbers on the right are those of the rows.
    const names = await types(page).locator('span:first-child').allTextContents();
    const folded = names.map(name => name.toLowerCase());
    expect(folded).toEqual([...folded].sort());
    let sum = 0;
    for (const name of names) {
        const number = Number(await type(page, name).locator('span').last().textContent());
        await expect(row(page, name)).toHaveCount(number);
        sum += number;
    }
    expect(sum).toBe(count);
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
});

test('filters by agent and by type, in the address', async ({ page, console }) => {
    await open(page, console);
    const all = await held(page);
    const before = await entries(page);
    await agent(page).pressSequentially('COLLECT');
    await expect(page).toHaveURL(/\?view=all&agent=COLLECT$/);
    expect(await entries(page)).toBe(before);
    await expect.poll(() => held(page)).toBeLessThan(all);
    await expect(row(page, 'publisher')).toHaveCount(0);
    await expect(type(page, 'INIT')).toHaveCount(0);
    await type(page, 'agent_registered').click();
    await expect(page).toHaveURL(/view=all&agent=COLLECT&type=agent_registered$/);
    expect(await entries(page)).toBe(before + 1);
    await expect(type(page, 'agent_registered')).toHaveAttribute('aria-pressed', 'true');
    await expect(rows(page)).toHaveCount(3);
    await expect.poll(() => fact(page)).toBe('3 events');
    await page.reload();
    await expect(rows(page)).toHaveCount(3);
    await expect(agent(page)).toHaveValue('COLLECT');
    await page.goBack();
    await expect(page).toHaveURL(/\?view=all&agent=COLLECT$/);
    await expect(type(page, 'agent_registered')).toHaveAttribute('aria-pressed', 'false');
    await expect(rows(page)).not.toHaveCount(3);
    await page.goForward();
    await expect(rows(page)).toHaveCount(3);
    await type(page, 'agent_registered').click();
    await expect(page).toHaveURL(/\?view=all&agent=COLLECT$/);
    // Edited in the middle, what is typed stays where it is typed.
    await agent(page).press('Home');
    await agent(page).press('ArrowRight');
    await agent(page).pressSequentially('xy', { delay: 30 });
    await expect(agent(page)).toHaveValue('CxyOLLECT');
    await agent(page).fill('');
    await expect(page).toHaveURL(/\/history\?view=all$/);
});

test('says when nothing matches, and takes the filters off', async ({ page, console }) => {
    await open(page, console, '?type=nothing&agent=nobody');
    await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' }))
        .toBeVisible();
    await expect.poll(() => fact(page)).toBe('No events');
    await expect(type(page, 'nothing')).toHaveAttribute('aria-pressed', 'true');
    await button(page, 'Clear filters').click();
    // The type had chosen the view, which stays.
    await expect(page).toHaveURL(/\/history\?view=all$/);
    await expect(rows(page).first()).toBeVisible();
    await expect(agent(page)).toHaveValue('');
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
});

test('says when nothing was recorded', async ({ page, console }) => {
    await only(page, 0);
    await page.goto(`${console.url}/history?type=agent_ready`);
    await expect(page.getByText('No events yet')).toBeVisible({ timeout: 20_000 });
    await expect(button(page, 'Clear filters')).toHaveCount(0);
});

test.describe('with a reason written as markup', () => {
    test.use({ options: { extras: ['markup'] } });

    test('keeps it text', async ({ page, console }) => {
        await open(page, console, '?view=all&agent=markup');
        const failed = row(page, 'markup failed');
        await expect(failed).toContainText('<img src=x onerror=alert(1)>');
        await failed.click();
        await expect(item(page, 'markup failed').locator('dd')
            .filter({ hasText: '<img src=x onerror=alert(1)>' })).toBeVisible();
        await expect(list(page).locator('img')).toHaveCount(0);
    });
});

test('opens a row, one at a time, with what was recorded', async ({ page, console }) => {
    await open(page, console);
    const failed = row(page, 'cleanup failed');
    await failed.click();
    await expect(failed).toHaveAttribute('aria-expanded', 'true');
    const details = item(page, 'cleanup failed');
    await expect(details.locator('dt')).toContainText(['workload', 'reason']);
    await expect(details).toContainText('orchestrator');
    await row(page, 'INIT').click();
    await expect(failed).toHaveAttribute('aria-expanded', 'false');
    await expect(list(page).locator('dl')).toHaveCount(1);
    await expect(button(page, 'Only this agent')).toHaveCount(0);
    await row(page, /publisher.*agent_ready/).click();
    await expect(items(page).filter({ hasText: 'Nothing else was recorded' })).toHaveCount(1);
});

test('an event of an agent leads to its logs', async ({ page, console }) => {
    await open(page, console);
    const logs = page.getByRole('link', { name: 'Logs of this agent' });
    await row(page, 'INIT').click();
    await expect(list(page).locator('dl')).toHaveCount(1);
    await expect(logs).toHaveCount(0);
    await row(page, 'cleanup failed').click();
    await expect(logs).toHaveAttribute('href', '/logs?agent=cleanup');
    await logs.click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Logs');
    await expect(page.getByRole('log')).toContainText('RuntimeError: disk full');
    await expect(page.getByRole('log')).not.toContainText('publisher');
});

test('opens, closes and filters from the keyboard', async ({ page, console }) => {
    await open(page, console);
    const ready = row(page, /publisher.*agent_ready/);
    await ready.focus();
    await page.keyboard.press('Enter');
    await expect(ready).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('Space');
    await expect(ready).toHaveAttribute('aria-expanded', 'false');
    await page.keyboard.press('Enter');
    await page.keyboard.press('Tab');
    await expect(button(page, 'Only this agent')).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\?view=all&agent=%22publisher%22$/);
    await expect(agent(page)).toHaveValue('"publisher"');
    await expect(row(page, 'collector')).toHaveCount(0);
    await expect(ready).toHaveAttribute('aria-expanded', 'true');
    await expect(button(page, 'Only this agent')).toBeFocused();
});

test('Only this agent shows that agent and no other, and says so once', async ({ page, console }) => {
    await open(page, console);
    const own = rows(page)
        .filter({ has: page.locator('span', { hasText: /^collector$/ }) }).first();
    await own.click();
    await expect(page.locator('dt').first()).toHaveText('agent');
    await expect(page.locator('dd').first()).toHaveText('collector');
    await button(page, 'Only this agent').click();
    await expect(agent(page)).toHaveValue('"collector"');
    await expect(page).toHaveURL(/\?view=all&agent=%22collector%22$/);
    await expect.poll(() => agentsOfRows(page)).toEqual(['collector']);
    const before = await entries(page);
    await button(page, 'Only this agent').click();
    await page.goBack();
    await expect(page).toHaveURL(/\/history\?view=all$/);
    expect(await entries(page)).toBe(before);
    // Without the quotes it is any part again.
    await agent(page).fill('collector');
    await expect.poll(() => agentsOfRows(page).then(found => found.length)).toBeGreaterThan(1);
});

test('Only this agent keeps the row pressed, however old', async ({ page, console }) => {
    await only(page, 0);
    await rewrite(page, (data, first) => {
        data.events = first ? Array.from({ length: 500 },
            (_, i) => told(i + 1, data.now - 500 + i, 'agent_ready', 'busy')) : [];
    });
    await open(page, console);
    await button(page, 'Show older').click();
    await button(page, 'Show older').click();
    await rows(page).last().click();
    await button(page, 'Only this agent').click();
    await expect(page).toHaveURL(/agent=%22busy%22/);
    await expect(rows(page)).toHaveCount(500);
    await expect(rows(page).last()).toHaveAttribute('aria-expanded', 'true');
    await expect(button(page, 'Only this agent')).toBeFocused();
    await expect(button(page, 'Only this agent')).toBeInViewport();
});

test('remembers the open row through a filter that leaves nothing', async ({ page, console }) => {
    await open(page, console);
    const ready = row(page, /publisher.*agent_ready/);
    await ready.click();
    await agent(page).fill('nobody');
    await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' }))
        .toBeVisible();
    await agent(page).fill('');
    await expect(ready).toHaveAttribute('aria-expanded', 'true');
});

test('a type with no events gives the focus on when it is taken off', async ({ page, console }) => {
    await open(page, console, '?agent=publisher&type=agent_error');
    await type(page, 'agent_error').focus();
    await page.keyboard.press('Enter');
    await expect(type(page, 'agent_error')).toHaveCount(0);
    await expect(type(page, 'agent_ready')).toBeFocused();
    // The last of them has no next.
    await page.goto(`${console.url}/history?type=zzz`);
    await type(page, 'zzz').focus();
    await page.keyboard.press('Enter');
    await expect(type(page, 'zzz')).toHaveCount(0);
    await expect(agent(page)).toBeFocused();
});

test('announces what matches when a filter changes, and only then', async ({ page, console }) => {
    await open(page, console);
    await expect(said(page)).toHaveAttribute('role', 'status');
    await expect(said(page)).toHaveText('');
    // Since: it moves when the limits drop an event, and nobody did anything.
    await expect(note(page)).not.toHaveAttribute('role', 'status');
    await agent(page).fill('collector');
    await expect(said(page)).toHaveText(/^\d+ events$/);
    const told = (await said(page).textContent())!;
    expect(told).toBe(await fact(page));
    await scale(console, 5);
    await expect.poll(() => fact(page), { timeout: 15_000 }).not.toBe(told);
    await expect(said(page)).toHaveText(told);
    await agent(page).fill('nobody');
    await expect(said(page)).toHaveText('No events match');
});

test.describe('on a scrolled page', () => {
    test.use({ viewport: { width: 1280, height: 520 } });

    test('a row forgotten with the focus gives it to its neighbour', async ({ page, console }) => {
        let later = false;
        await rewrite(page, (data, first) => {
            // The twentieth is a heartbeat, which two newer ones of its agent replace.
            data.events = first ? Array.from({ length: 40 }, (_, i) => told(
                i + 1, data.now - 40 + i, i === 19 ? 'agent_heartbeat' : 'agent_ready',
                `a${i + 1}.`)) : [];
            if (later) {
                data.events = [41, 42].map(seq => told(seq, data.now, 'agent_heartbeat', 'a20.'));
                later = false;
            }
        });
        await open(page, console);
        await row(page, 'a20.').focus();
        expect(await scrolled(page)).toBeGreaterThan(0);
        // A row above the one that goes: nobody has scrolled away from it.
        const before = await y(row(page, 'a22.'));
        later = true;
        await expect(row(page, 'a20.')).toHaveCount(2);
        await expect(row(page, 'a19.')).toBeFocused();
        // Within the pixel that the browser rounds while the new ones enter.
        expect(Math.abs(await y(row(page, 'a22.')) - before)).toBeLessThan(1);
    });

    test('several forgotten at once give the focus to the nearest left', async ({ page, console }) => {
        // The twentieth and the two below it are heartbeats that newer ones replace.
        const beating = ['a18.', 'a19.', 'a20.'];
        let later = false;
        await rewrite(page, (data, first) => {
            data.events = first ? Array.from({ length: 40 }, (_, i) => told(
                i + 1, data.now - 40 + i,
                beating.includes(`a${i + 1}.`) ? 'agent_heartbeat' : 'agent_ready', `a${i + 1}.`)) : [];
            if (later) {
                data.events = [...beating, ...beating].map(
                    (name, i) => told(41 + i, data.now, 'agent_heartbeat', name));
                later = false;
            }
        });
        await open(page, console);
        await row(page, 'a20.').focus();
        later = true;
        await expect(row(page, 'a20.')).toHaveCount(2);
        await expect(row(page, 'a21.')).toBeFocused();
    });

    /** The orchestrator stops answering, and then answers again. */
    const lose = (page: Page) => page.route('**/api/workloads', route => route.abort());
    async function find(page: Page) {
        await page.unroute('**/api/workloads');
        await expect(lost(page)).toHaveCount(0, { timeout: 30_000 });
    }

    for (const [where, by] of [['at the top', 0], ['scrolled', 120]] as const) {
        test(`an open row stays when the orchestrator is lost and found, ${where}`, async (
            { page, console },
        ) => {
            await open(page, console);
            const target = rows(page).nth(1);
            await target.click();
            await page.evaluate(delta => scrollBy(0, delta), by);
            const before = await y(target);
            await lose(page);
            await expect(lost(page)).toBeVisible();
            await expect.poll(() => y(target)).toBe(before);
            await find(page);
            await expect.poll(() => y(target)).toBe(before);
        });
    }

    test('a row opened while it is lost stays when it is found', async ({ page, console }) => {
        await open(page, console);
        await lose(page);
        await expect(lost(page)).toBeVisible();
        const target = rows(page).nth(1);
        await target.click();
        expect(await scrolled(page)).toBe(0);
        const before = await y(target);
        await find(page);
        await expect.poll(() => y(target)).toBe(before);
        const top = () => page.locator('main').evaluate(main => main.style.paddingTop);
        expect(await top()).not.toBe('');
        // Once it is closed nothing is left of the room it had on top.
        await target.click();
        expect(await top()).toBe('');
        expect(await y(target)).toBeLessThan(before);
    });
});

test.describe('while events arrive', () => {
    // A short window, so that there is something to scroll.
    test.use({ viewport: { width: 1280, height: 520 } });

    /** Scale, and wait until what it brings is in the list. */
    async function arrive(page: Page, console: Console, replicas: number) {
        const before = await held(page);
        await scale(console, replicas);
        await expect.poll(() => held(page), { timeout: 15_000 }).toBeGreaterThan(before);
        await page.waitForTimeout(2500);
    }

    test('a new event enters on top', async ({ page, console }) => {
        await open(page, console);
        const moves = await watchMoves(page);
        const newest = (await rows(page).first().getAttribute('title'))!;
        await arrive(page, console, 5);
        await expect(rows(page).first()).not.toHaveAttribute('title', newest);
        expect(await page.evaluate(() => scrollY)).toBe(0);
        expect(await moves()).toBeGreaterThan(0);
    });

    test('an open row does not move, at the top of the page', async ({ page, console }) => {
        await open(page, console);
        const target = rows(page).nth(1);
        const title = (await target.getAttribute('title'))!;
        await target.click();
        const opened = list(page).locator(`button[title="${title}"]`).first();
        const before = await y(opened);
        expect(await page.evaluate(() => scrollY)).toBe(0);
        const moves = await watchMoves(page);
        await arrive(page, console, 5);
        await arrive(page, console, 3);
        expect(await y(opened)).toBe(before);
        expect(await moves()).toBe(0);
    });

    test('an open row does not move, scrolled', async ({ page, console }) => {
        await open(page, console);
        const failed = row(page, 'cleanup failed');
        await failed.click();
        // Not the wheel: it scrolls a moment later, after the row was measured.
        const [from, to] = await page.evaluate(() => {
            const before = scrollY;
            scrollBy(0, 120);
            return [before, scrollY];
        });
        expect(to).toBeGreaterThan(from!);
        const before = await y(failed);
        await arrive(page, console, 5);
        expect(await y(failed)).toBe(before);
    });

    test('an open row does not move on a page too short to scroll', async ({ page, console }) => {
        await page.setViewportSize({ width: 1280, height: 1100 });
        await open(page, console, '?type=agent_registered');
        const target = row(page, 'publisher started a replica');
        await target.click();
        const before = await y(target);
        expect(await page.evaluate(
            () => document.documentElement.scrollHeight <= innerHeight)).toBe(true);
        await arrive(page, console, 6);
        expect(await y(target)).toBe(before);
        // Closing it moves nothing either.
        await target.click();
        expect(await y(target)).toBe(before);
    });

    const room = (page: Page) => page.locator('main').evaluate(main => main.style.paddingBottom);

    test('takes back the room it made when nothing matches', async ({ page, console }) => {
        await page.setViewportSize({ width: 1280, height: 1100 });
        await open(page, console, '?type=agent_registered');
        await row(page, 'publisher started a replica').click();
        await arrive(page, console, 6);
        expect(await room(page)).not.toBe('');
        await agent(page).fill('nobody');
        await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' }))
            .toBeInViewport();
        expect(await room(page)).toBe('');
    });

    test('keeps in place the row that a resize has moved', async ({ page, console }) => {
        await page.setViewportSize({ width: 800, height: 700 });
        await openTold(page, console, '?view=all');
        const failed = row(page, 'cleanup failed');
        await failed.click();
        // The rows above it become taller.
        await page.setViewportSize({ width: 500, height: 700 });
        await page.waitForTimeout(500);
        const before = await y(failed);
        await arrive(page, console, 5);
        expect(await y(failed)).toBe(before);
    });
});

test('shows 200 events at a time', async ({ page, console }) => {
    let more = 0;
    await rewrite(page, (data, first) => {
        const events = first ? Array.from({ length: 450 }, (_, i) => i + 1)
            : Array.from({ length: more }, (_, i) => 451 + i);
        if (!first) more = 0;
        data.events = events.map(seq => told(seq, data.now - 1000 + seq, 'agent_ready', `a${seq}.`));
    });
    await open(page, console);
    await expect(rows(page)).toHaveCount(200);
    await expect.poll(() => fact(page)).toBe('450 events');
    more = 3;
    await expect(rows(page)).toHaveCount(203);
    await expect(rows(page).last()).toContainText('a251.');
    await button(page, 'Show older').click();
    await expect(rows(page)).toHaveCount(403);
    await expect(row(page, 'a250.')).toBeFocused();
    await button(page, 'Show older').click();
    await expect(rows(page)).toHaveCount(453);
    await expect(row(page, 'a50.')).toBeFocused();
    await expect(button(page, 'Show older')).toHaveCount(0);
});

test('a filter changed with a row open stays on the screen', async ({ page, console }) => {
    await page.setViewportSize({ width: 390, height: 420 });
    await visit(page, console, '?view=all');
    // Among the oldest: far below the filters.
    await row(page, /publisher.*agent_registered/).click();
    await agent(page).scrollIntoViewIfNeeded();
    // A letter every name has: the open row stays far below.
    await agent(page).pressSequentially('l');
    await expect(row(page, 'INIT')).toHaveCount(0);
    await expect(agent(page)).toBeInViewport();
    const choose = async (name: string) => {
        await fold(page).click();
        await type(page, name).click();
    };
    await choose('agent_started');
    await expect(row(page, /publisher.*agent_registered/)).toHaveCount(0);
    await expect(fold(page)).toBeInViewport();
    // Its filter off again, the row is back as it was left.
    await choose('agent_started');
    await choose('agent_registered');
    await expect(row(page, /publisher.*agent_registered/)).toHaveAttribute('aria-expanded', 'true');
    await expect(fold(page)).toBeInViewport();
});

test('keeps a chosen type when its last event is forgotten', async ({ page, console }) => {
    let later = false;
    await rewrite(page, data => {
        if (!later) return;
        // The store has dropped events never read: what was held goes with them.
        const info = data.capacity_info.stores.__default__;
        Object.assign(info, { capacity: 1, current_size: 1, oldest_seq: 10_000 });
        data.events = [told(10_000, data.now, 'agent_ready', 'late')];
    });
    await open(page, console, '?type=agent_error');
    await expect(rows(page)).toHaveCount(1);
    await rows(page).click();
    await rows(page).focus();
    later = true;
    await expect(rows(page)).toHaveCount(0);
    await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' }))
        .toBeVisible();
    await expect(type(page, 'agent_error')).toHaveAttribute('aria-pressed', 'true');
    await expect(type(page, 'agent_error')).toContainText('0');
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
});

test('says that only two heartbeats are kept', async ({ page, console }) => {
    await only(page, 2, 'agent_heartbeat');
    await open(page, console);
    const line = page.getByText('Only the last two heartbeats of each agent are kept.');
    await expect(line).toHaveCount(0);
    await type(page, 'agent_heartbeat').click();
    await expect(line).toBeVisible();
});

test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 844 } });
    const sideways = (page: Page) => page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth);

    test('the first screen has the headline, the view, the field and five rows', async (
        { page, console },
    ) => {
        await openTold(page, console);
        await scale(console, 5);
        // One row with the first three, if they come within five seconds of them.
        const joined = row(page, /collector started [25] replicas/);
        await expect(joined).toBeVisible({ timeout: 15_000 });
        for (const shown of [page.getByTestId('fact'), view(page, 'Every event'), workload(page),
            rows(page).nth(4)]) {
            await expect(shown).toBeInViewport({ ratio: 1 });
        }
        expect(await y(workload(page))).toBeLessThan(await y(rows(page).first()));
        await expect(fold(page)).toHaveCount(0);
        await joined.click();
        await parts(page).first().click();
        expect(await sideways(page)).toBeLessThanOrEqual(0);
    });

    test('a sentence has a second line if it needs one, and no more', async (
        { page, console },
    ) => {
        const end = (seq: number, at: number, data: Record<string, string>): Told => ({
            ...replica(seq, at, 'temperature-disk', 'agent_terminated'),
            data: { workload: 'temperature-disk', workload_type: 'deployment', ...data },
        });
        await rewrite(page, (data, first) => {
            const start = replica(1, data.now - 90, 'temperature-disk');
            data.events = first ? [
                { ...start, data: { ...start.data, revision: '2' } },
                end(2, data.now - 90, { outcome: 'cancelled', revision: '1' }),
                end(3, data.now - 80, { outcome: 'failed', reason: 'no room left '.repeat(20) }),
                replica(4, data.now - 70, 'web'),
            ] : [];
        });
        await openTold(page, console);
        const whole = (text: string) => row(page, text).locator('> span').evaluate(words =>
            words.scrollHeight <= words.clientHeight && words.scrollWidth <= words.clientWidth);
        const height = async (text: string) => (await row(page, text).boundingBox())!.height;
        const told = 'temperature-disk replaced a replica, now on revision 2';
        expect(await whole(told)).toBe(true);
        expect(await height('web started')).toBe(44);
        expect(await height(told)).toBe(64);
        expect(await height('temperature-disk failed')).toBe(64);
        expect(await whole('temperature-disk failed')).toBe(false);
        expect(await sideways(page)).toBeLessThanOrEqual(0);
        // With room for it, a line is a line.
        await page.setViewportSize({ width: 1000, height: 844 });
        expect(await height(told)).toBe(44);
        expect(await height('temperature-disk failed')).toBe(44);
    });

    test('the only type, taken off, gives the focus to the field', async ({ page, console }) => {
        await visit(page, console, '?view=all&agent=nobody&type=agent_error');
        await fold(page).click();
        await type(page, 'agent_error').click();
        // With no type left there is nothing to fold.
        await expect(fold(page)).toHaveCount(0);
        await expect(agent(page)).toBeFocused();
    });

    test('the types are folded, and the fold says the one chosen', async ({ page, console }) => {
        await visit(page, console, '?view=all');
        await expect(fold(page)).toHaveText('Filter by type');
        await expect(types(page)).toHaveCount(0);
        expect(await y(agent(page))).toBeLessThan(await y(fold(page)));
        expect(await y(fold(page))).toBeLessThan(await y(rows(page).first()));
        await fold(page).focus();
        await page.keyboard.press('Enter');
        await expect(type(page, 'agent_error')).toBeVisible();
        await type(page, 'agent_error').focus();
        await page.keyboard.press('Enter');
        await expect(fold(page)).toHaveText('Type: agent_error');
        await expect(fold(page)).toBeFocused();
        await expect(types(page)).toHaveCount(0);
        await expect(rows(page)).toHaveCount(1);
        expect(await sideways(page)).toBeLessThanOrEqual(0);
        // Open, it says what it is for; the same type again takes it off.
        await page.keyboard.press('Enter');
        await expect(fold(page)).toHaveText('Filter by type');
        await expect(type(page, 'agent_error')).toHaveAttribute('aria-pressed', 'true');
        await type(page, 'agent_error').click();
        await expect(fold(page)).toHaveText('Filter by type');
        await expect(types(page)).toHaveCount(0);
        await expect(page).toHaveURL(/\?view=all$/);
        await row(page, 'cleanup failed').click();
        expect(await sideways(page)).toBeLessThanOrEqual(0);
    });
});

test('tells what happened, in sentences', async ({ page, console }) => {
    await openTold(page, console);
    await expect(view(page, 'What happened')).toHaveAttribute('aria-pressed', 'true');
    for (const sentence of ['collector started 3 replicas', 'publisher started a replica',
        'nightly-report is done', 'cleanup started', 'cleanup failed, RuntimeError: disk full']) {
        await expect(rows(page).filter({ hasText: sentence })).toHaveCount(1);
    }
    // 3 replicas, 1 replica, 2 Jobs that started and ended.
    await expect(rows(page)).toHaveCount(6);
    expect(await fact(page)).toBe('8 events');
    await expect(rows(page).first().locator('time')).toHaveText(/^\d\d:\d\d$/);
    await expect(row(page, 'cleanup failed').locator('svg')).toHaveCount(1);
    await expect(row(page, 'cleanup started').locator('svg')).toHaveCount(0);
    await expect(list(page)).not.toContainText('agent_');
    await expect(types(page)).toHaveCount(0);
    await expect(agent(page)).toHaveCount(0);
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
    // The Overview counts the same.
    await page.goto(console.url);
    const sums = page.getByRole('main').getByRole('listitem');
    await expect(sums.filter({ hasText: 'changes' })).toBeVisible({ timeout: 20_000 });
    expect(await words(sums.filter({ hasText: 'failure' }))).toBe('1 failure');
    expect(await words(sums.filter({ hasText: 'changes' }))).toBe('5 changes');
});

test('tells a rollout in one line', async ({ page, console }) => {
    await openTold(page, console);
    console.tell('rollout collector');
    const rolled = row(page, 'collector replaced 3 replicas, now on revision 2');
    await expect(rolled).toBeVisible({ timeout: 20_000 });
    // Below it only the start of the first revision: nothing of the rollout is apart.
    await expect(row(page, /collector (started|stopped)/)).toHaveText(
        [/collector started 3 replicas/]);
    await rolled.click();
    await expect(parts(page)).toHaveCount(6);
    await expect(parts(page).filter({ hasText: 'started' })).toHaveCount(3);
    await expect(parts(page).filter({ hasText: 'stopped' })).toHaveCount(3);
});

test('an open row that becomes a rollout keeps what is open, and says which is which', async (
    { page, console },
) => {
    await openTold(page, console);
    await scale(console, 2);
    const opened = row(page, /^\d\d:\d\d ?collector (stopped a replica|replaced)/).first();
    await expect(opened).toContainText('collector stopped a replica', { timeout: 15_000 });
    await opened.click();
    const data = (await page.locator('[data-recorded]').elementHandle())!;
    const name = await page.locator('dd').first().textContent();
    console.tell('rollout collector');
    await expect(opened).toContainText('collector replaced', { timeout: 20_000 });
    await expect(opened).toHaveAttribute('aria-expanded', 'true');
    // The one that was read is still open, with the word it had no need of when alone.
    expect(await data.evaluate(element => element.isConnected)).toBe(true);
    await expect(page.locator('dd').first()).toHaveText(name!);
    await expect(parts(page).first()).toHaveAttribute('aria-expanded', 'true');
    await expect(parts(page).first()).toContainText('stopped');
    await expect(parts(page).nth(1)).toHaveAttribute('aria-expanded', 'false');
    await expect(parts(page).nth(1)).toContainText('started');
});

test.describe('of a manifest', () => {
    test.use({ options: { server: ['--allow-control'], program: EXAMPLE } });

    test('two rollouts and a scale that go on together are a row each', async ({ page, console }) => {
        test.setTimeout(90_000);
        const set = (text: string, ...path: string[]) => ({ op: 'set', path, text });
        const names = ['system-disk', 'temp-disk'];
        await applyElsewhere(console, [set('9', 'orchestrator', 'maxWorkers'),
            ...names.map(name => set('2', 'deployments', name, 'replicas'))]);
        await openTold(page, console);
        // Both read the ConfigMap. Two more seconds are for the replicas to be available.
        await page.waitForTimeout(5000);
        await applyElsewhere(console, [set('5', 'deployments', 'temp-disk', 'replicas'),
            set('12.0', 'configMaps', 'disk-defaults', 'min_free_percent')]);
        for (const name of names) {
            await expect(row(page, `${name} replaced 2 replicas, now on revision 2`))
                .toHaveCount(1, { timeout: 40_000 });
            await expect(row(page, `${name} replaced`)).toHaveCount(1);
            await expect(row(page, `${name} stopped`)).toHaveCount(0);
        }
        await expect(row(page, 'temp-disk started 3 replicas')).toHaveCount(1);
    });
});

test('the view is in the address, and the name asked for survives it', async (
    { page, console },
) => {
    await openTold(page, console);
    const told = await held(page);
    const before = await entries(page);
    await view(page, 'Every event').click();
    await expect(page).toHaveURL(/\/history\?view=all$/);
    await expect(row(page, 'INIT')).toHaveCount(1);
    expect(await held(page)).toBeGreaterThan(told);
    await expect(said(page)).toHaveText(await fact(page));
    expect(await entries(page)).toBe(before + 1);
    await page.reload();
    await expect(row(page, 'INIT')).toHaveCount(1);
    await page.goBack();
    await expect(page).toHaveURL(/\/history$/);
    await expect(rows(page)).toHaveCount(6);
    await page.goForward();
    await agent(page).fill('publisher');
    await type(page, 'agent_ready').click();
    await expect(page).toHaveURL(/\?view=all&agent=publisher&type=agent_ready$/);
    // Only the events recorded have a type.
    await view(page, 'What happened').click();
    await expect(page).toHaveURL(/\?agent=publisher$/);
    await expect(workload(page)).toHaveValue('publisher');
    await expect(rows(page)).toHaveCount(1);
    await page.goBack();
    await expect(type(page, 'agent_ready')).toHaveAttribute('aria-pressed', 'true');
});

test('what happened drops the name of a replica, and back restores it', async (
    { page, console },
) => {
    await openTold(page, console);
    await row(page, 'publisher started a replica').click();
    await button(page, 'Every event of this agent').click();
    await expect(page).toHaveURL(`${console.url}/history?agent=%22publisher%22&view=all`);
    // That is the name of a workload too, and it stays.
    await view(page, 'What happened').click();
    await expect(page).toHaveURL(`${console.url}/history?agent=%22publisher%22`);
    await workload(page).fill('');
    await row(page, 'collector started 3 replicas').click();
    // The first replica has the name of the workload, the others one of their own.
    await parts(page).nth(2).click();
    await button(page, 'Every event of this agent').click();
    await expect(agent(page)).toHaveValue(/^"collector-.+"$/);
    const quoted = await agent(page).inputValue();
    await view(page, 'What happened').click();
    await expect(page).toHaveURL(`${console.url}/history`);
    await expect(workload(page)).toHaveValue('');
    await expect(rows(page)).toHaveCount(6);
    await page.goBack();
    await expect(agent(page)).toHaveValue(quoted);
});

test('a type alone in the address means every event', async ({ page, console }) => {
    await open(page, console, '?type=agent_error');
    await expect(view(page, 'Every event')).toHaveAttribute('aria-pressed', 'true');
    await expect(rows(page)).toHaveCount(1);
    await type(page, 'agent_error').click();
    await expect(page).toHaveURL(/\?view=all$/);
    await expect(row(page, 'INIT')).toHaveCount(1);
});

test('finds a workload by its name, whole between quotes', async ({ page, console }) => {
    await rewrite(page, (data, first) => {
        const at = data.now - 60;
        data.events = first ? [
            replica(1, at, 'web'), replica(2, at, 'web'), replica(3, at, 'web-admin'),
            replica(4, at + 10, 'web'),
        ] : [];
    });
    await openTold(page, console);
    const sentences = rows(page).locator('> span');
    const all = ['web started a replica', 'web-admin started a replica', 'web started 2 replicas'];
    await expect(sentences).toHaveText(all);
    await workload(page).fill('WEB');
    await expect(page).toHaveURL(/\?agent=WEB$/);
    await expect(sentences).toHaveText(all);
    // The rows are those there were: a filter joins none.
    await workload(page).fill('"web"');
    await expect(sentences).toHaveText([all[0]!, all[2]!]);
    await expect.poll(() => fact(page)).toBe('3 events');
    await workload(page).fill('web-3.');
    await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' })).toBeVisible();
    await button(page, 'Clear filters').click();
    await expect(sentences).toHaveText(all);
});

test('a joined row lists its events, each with its data', async ({ page, console }) => {
    // Tall, so that pressing a row does not scroll to it.
    await page.setViewportSize({ width: 1280, height: 1600 });
    await openTold(page, console);
    const joined = row(page, 'collector started 3 replicas');
    await joined.click();
    await expect(parts(page)).toHaveCount(3);
    await expect(parts(page).first()).toHaveText(/^\d\d:\d\d:\d\dcollector$/);
    await expect(list(page).locator('dl')).toHaveCount(0);
    await parts(page).nth(0).click();
    await expect(page.locator('dd').first()).toHaveText('collector');
    // The one above closes, and the one pressed stays where it is.
    const before = await y(parts(page).nth(2));
    await parts(page).nth(2).click();
    expect(await y(parts(page).nth(2))).toBe(before);
    await expect(list(page).locator('dl')).toHaveCount(1);
    const name = (await page.locator('dd').first().textContent())!;
    expect(name).toMatch(/^collector-/);
    // From there to all that this agent did, with that event open.
    await button(page, 'Every event of this agent').click();
    await expect(page).toHaveURL(`${console.url}/history?agent=%22${name}%22&view=all`);
    await expect.poll(() => agentsOfRows(page)).toEqual([name]);
    const opened = row(page, 'agent_registered');
    await expect(opened).toHaveAttribute('aria-expanded', 'true');
    await expect(opened).toBeFocused();
    await expect(opened).toBeInViewport();
    await page.goBack();
    await expect(joined).toHaveAttribute('aria-expanded', 'true');
    await joined.click();
    // One alone shows its data at once.
    await row(page, 'publisher started a replica').click();
    await expect(parts(page)).toHaveCount(0);
    await expect(page.locator('dd').first()).toHaveText('publisher');
});

test('shows 200 rows at a time, however many events they join', async ({ page, console }) => {
    await rewrite(page, (data, first) => {
        // Two of each, a minute from the next two.
        data.events = first ? Array.from({ length: 500 }, (_, i) => replica(
            i + 1, data.now - 60 * (250 - Math.floor(i / 2)), 'web')) : [];
    });
    await openTold(page, console);
    await expect(rows(page)).toHaveCount(200);
    expect(await fact(page)).toBe('500 events');
    await button(page, 'Show older').click();
    await expect(rows(page)).toHaveCount(250);
    await expect(items(page).nth(200).locator('> button')).toBeFocused();
});

test.describe('while replicas come and go', () => {
    // A short window, so that there is something to scroll.
    test.use({ viewport: { width: 1280, height: 520 } });

    /** A replica started a moment ago, and what comes at the readings that follow. */
    async function story(page: Page) {
        let coming: string[] = [];
        let last = 40;
        await rewrite(page, (data, first) => {
            // 39 of an hour ago, and one of now.
            data.events = first ? Array.from({ length: 40 }, (_, i) => replica(
                i + 1, i < 39 ? data.now - 3600 + 10 * i : data.now, 'web')) : coming.map(
                name => replica(++last, data.now, name));
            if (!first) coming = [];
        });
        return (...names: string[]) => { coming = names; };
    }

    test('one more joins the row there is, which does not enter again', async (
        { page, console },
    ) => {
        const come = await story(page);
        await openTold(page, console);
        const moves = await watchMoves(page);
        const newest = rows(page).first();
        const before = await y(newest);
        come('web');
        await expect(newest).toContainText('web started 2 replicas');
        await expect(rows(page)).toHaveCount(40);
        expect(await y(newest)).toBe(before);
        expect(await moves()).toBe(0);
        come('mail');
        await expect(rows(page)).toHaveCount(41);
        await expect.poll(moves).toBeGreaterThan(0);
    });

    for (const [where, by] of [['at the top', 0], ['scrolled', 120]] as const) {
        test(`one that joins an open row leaves it as it is, ${where}`, async (
            { page, console },
        ) => {
            const come = await story(page);
            await openTold(page, console);
            const opened = list(page).locator('li[data-seq="40"] > button');
            await opened.click();
            await expect(page.locator('dd').first()).toHaveText('web-40.');
            await page.evaluate(delta => scrollBy(0, delta), by);
            const read = page.locator('dd').first();
            const before = await y(read);
            const moves = await watchMoves(page);
            // One joins it, another is a row above.
            come('web', 'mail');
            await expect(opened).toContainText('web started 2 replicas');
            await expect(rows(page)).toHaveCount(41);
            await expect(opened).toHaveAttribute('aria-expanded', 'true');
            expect(await y(read)).toBe(before);
            expect(await moves()).toBe(0);
            // What was being read is still there, under its own event.
            await expect(parts(page)).toHaveCount(2);
            await expect(parts(page).first()).toHaveAttribute('aria-expanded', 'true');
            await expect(page.locator('dd').first()).toHaveText('web-40.');
        });
    }

    for (const [where, by] of [['at the top', 0], ['scrolled', 120]] as const) {
        test(`a row of one that gets another keeps what is under it, ${where}`, async (
            { page, console },
        ) => {
            const come = await story(page);
            await openTold(page, console);
            await list(page).locator('li[data-seq="40"] > button').click();
            const other = button(page, 'Every event of this agent');
            await other.focus();
            await page.evaluate(delta => scrollBy(0, delta), by);
            const kept = (await other.elementHandle())!;
            const before = [await y(other), await y(page.locator('dd').first())];
            come('web');
            await expect(parts(page)).toHaveCount(2);
            await expect(other).toBeFocused();
            expect(await kept.evaluate(element => element.isConnected)).toBe(true);
            expect([await y(other), await y(page.locator('dd').first())]).toEqual(before);
        });
    }

    test.describe('on a phone', () => {
        test.use({ viewport: { width: 390, height: 844 } });

        test('the data stays as wide and where it was when its row gets another', async (
            { page, console },
        ) => {
            const come = await story(page);
            await openTold(page, console);
            await list(page).locator('li[data-seq="40"] > button').click();
            const data = page.locator('dl');
            const before = await data.boundingBox();
            come('web');
            await expect(parts(page)).toHaveCount(2);
            expect(await data.boundingBox()).toEqual(before);
        });
    });

    test('a scale is one row, and one change of the Overview', async ({ page, console }) => {
        await openTold(page, console);
        // Later than that they are no longer of the scale that started the first three.
        await page.waitForTimeout(5000);
        await scale(console, 8);
        await expect(rows(page).first()).toContainText('collector started 5 replicas',
            { timeout: 15_000 });
        await scale(console, 3);
        await expect(rows(page).first()).toContainText('collector stopped 5 replicas',
            { timeout: 15_000 });
        await page.goto(console.url);
        const drawing = page.getByRole('slider', { name: 'Agents over time' });
        await drawing.focus();
        // Back from now, to the moment that has it.
        await expect.poll(async () => {
            const told = await drawing.getAttribute('aria-valuetext');
            await drawing.press('ArrowLeft');
            return told;
        }, { timeout: 20_000 }).toContain('collector stopped 5 replicas');
    });
});

test.describe('by day', () => {
    // The 25th of October has 25 hours there.
    test.use({ timezoneId: 'Europe/Rome' });
    const at = (text: string) => Date.parse(text) / 1000;

    /** Five events of three days, read at `now()`. */
    const calendar = (page: Page, now: () => number) => rewrite(page, (data, first) => {
        data.now = now();
        data.events = first ? [
            replica(1, at('2026-10-24T23:50:00+02:00'), 'web'),
            replica(2, at('2026-10-25T00:10:00+02:00'), 'mail'),
            replica(3, at('2026-10-25T23:59:58+01:00'), 'web'),
            replica(4, at('2026-10-26T00:00:01+01:00'), 'web'),
            replica(5, at('2026-10-26T00:20:09+01:00'), 'mail'),
        ] : [];
    });

    test('each has its heading, and the times no date', async ({ page, console }) => {
        await calendar(page, () => at('2026-10-26T00:30:00+01:00'));
        await openTold(page, console);
        await expect(days(page)).toHaveText(['Today', 'Yesterday', '24 October']);
        // Joined across midnight, it is of the day it began.
        await expect(rows(page).locator('time')).toHaveText(['00:20', '23:59', '00:10', '23:50']);
        await expect(rows(page).nth(1)).toContainText('web started 2 replicas');
        await expect(note(page)).toHaveText('Since 24 Oct 23:50');
        await expect(page.getByRole('list', { name: 'Yesterday' }).locator('li[data-seq]'))
            .toHaveCount(2);
        await view(page, 'Every event').click();
        await expect(days(page)).toHaveText(['Today', 'Yesterday', '24 October']);
        await expect(rows(page).locator('time')).toHaveText(
            ['00:20:09', '00:00:01', '23:59:58', '00:10:00', '23:50:00']);
    });

    test('they change at midnight, with the page open', async ({ page, console }) => {
        let now = at('2026-10-26T23:59:40+01:00');
        await calendar(page, () => now);
        await openTold(page, console);
        await rows(page).first().click();
        const before = await y(rows(page).first());
        now = at('2026-10-27T00:00:02+01:00');
        await expect(days(page)).toHaveText(['Yesterday', '25 October', '24 October']);
        await expect(rows(page).first()).toHaveAttribute('aria-expanded', 'true');
        expect(await y(rows(page).first())).toBe(before);
    });
});

test('says that nothing started or stopped, where the rest was dropped', async (
    { page, console },
) => {
    await rewrite(page, (data, first) => {
        Object.assign(data.capacity_info.stores.__default__,
            { capacity: 3, current_size: 3, oldest_seq: 100 });
        data.events = first
            ? [100, 101, 102].map(seq => told(seq, data.now - 60, 'agent_ready', 'web')) : [];
    });
    await visit(page, console);
    const line = page.getByText('Nothing started or stopped lately');
    await expect(line).toBeVisible();
    await expect(button(page, 'Clear filters')).toHaveCount(0);
    await page.goto(console.url);
    await expect(page.getByRole('listitem').filter({ hasText: 'No changes' }))
        .toBeVisible({ timeout: 20_000 });
});

test.describe('with agents that call each other', () => {
    const PROGRAM = fileURLToPath(new URL('map_engine.py', import.meta.url));
    test.use({ options: { program: {
        prepare: async (_, port) => [PROGRAM, String(port)],
        workloads: { publisher: 1, workers: 3, collector: 2, lost: 1, nightly: 0 },
    } } });

    test('the calls are read on their own, when they are chosen', async ({ page, console }) => {
        await open(page, console);
        const calls = type(page, 'CAPABILITY_INVOKED');
        const hint = page.getByText('The calls to the Services are not in this list');
        await expect(calls).toHaveCount(0);
        await expect(hint).toHaveCount(0);
        // A link to them, before there are any.
        await open(page, console, '?type=CAPABILITY_INVOKED');
        await expect(page.getByRole('paragraph').filter({ hasText: 'No events match' }))
            .toBeVisible();
        await button(page, 'Clear filters').click();
        const before = await held(page);

        console.tell('call collector');
        console.tell('call collector 700');
        console.tell('call lost');
        await expect(calls).toHaveText('CAPABILITY_INVOKED3');
        await expect(hint).toBeVisible();
        await expect(row(page, 'CAPABILITY_INVOKED')).toHaveCount(0);
        expect(await held(page)).toBe(before);

        await calls.click();
        await expect(page).toHaveURL(/type=CAPABILITY_INVOKED/);
        await expect(rows(page)).toHaveCount(3);
        await expect(row(page, 'collector called save of store: store_full, At most 100'))
            .toHaveCount(1);
        // New ones come in while they are shown.
        console.tell('call collector');
        await expect(rows(page)).toHaveCount(4);

        // By who called, and by who answered.
        await agent(page).fill('lost');
        await expect(rows(page)).toHaveCount(1);
        await expect(calls).toHaveText('CAPABILITY_INVOKED1');
        await agent(page).fill('publisher');
        await expect(rows(page)).toHaveCount(3);
        await agent(page).fill('');
        await calls.click();
        await expect(rows(page)).toHaveCount(before);

        await view(page, 'What happened').click();
        await expect(list(page)).not.toContainText('called');
    });
});
