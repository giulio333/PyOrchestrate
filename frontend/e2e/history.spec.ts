import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import type { Locator, Page } from '@playwright/test';
import { type Console, expect, test } from './server';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PYTHON = process.env.PYTHON ?? `${ROOT}.venv/bin/python`;
const DAY_S = 86_400;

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

const list = (page: Page) => page.getByRole('list', { name: 'Events' });
const items = (page: Page) => list(page).getByRole('listitem');
const rows = (page: Page) => list(page).locator('li > button');
const row = (page: Page, text: string | RegExp) => rows(page).filter({ hasText: text });
const item = (page: Page, text: string) => items(page).filter(
    { has: page.locator('button', { hasText: text }) });
const types = (page: Page) => page.getByRole('group', { name: 'Type' }).getByRole('button');
const type = (page: Page, name: string) => types(page).filter(
    { hasText: new RegExp(`^${name}\\d+$`) });
const agent = (page: Page) => page.getByRole('textbox', { name: 'Agent' });
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const note = (page: Page) => page.getByTestId('note');
const y = async (locator: Locator) => (await locator.boundingBox())!.y;
const entries = (page: Page) => page.evaluate(() => history.length);

/** What a screen reader is told of the headline: the rolling figures are left out. */
const fact = (page: Page) => page.getByTestId('fact').evaluate(element => {
    const copy = element.cloneNode(true) as Element;
    copy.querySelectorAll('[aria-hidden="true"]').forEach(hidden => hidden.remove());
    return copy.textContent!.replace(/\s+/g, ' ').trim();
});
const held = async (page: Page) => Number((await fact(page)).split(' ')[0]);

async function open(page: Page, console: Console, search = '') {
    await page.goto(`${console.url}/history${search}`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('History', { timeout: 20_000 });
    await expect(types(page).first()).toBeVisible({ timeout: 20_000 });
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
    expect(names).toEqual([...names].sort());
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
    await expect(page).toHaveURL(/\?agent=COLLECT$/);
    expect(await entries(page)).toBe(before);
    await expect.poll(() => held(page)).toBeLessThan(all);
    await expect(row(page, 'publisher')).toHaveCount(0);
    await expect(type(page, 'INIT')).toHaveCount(0);
    await type(page, 'agent_registered').click();
    await expect(page).toHaveURL(/agent=COLLECT&type=agent_registered$/);
    expect(await entries(page)).toBe(before + 1);
    await expect(type(page, 'agent_registered')).toHaveAttribute('aria-pressed', 'true');
    await expect(rows(page)).toHaveCount(3);
    await expect.poll(() => fact(page)).toBe('3 events');
    await page.reload();
    await expect(rows(page)).toHaveCount(3);
    await expect(agent(page)).toHaveValue('COLLECT');
    await page.goBack();
    await expect(page).toHaveURL(/\?agent=COLLECT$/);
    await expect(type(page, 'agent_registered')).toHaveAttribute('aria-pressed', 'false');
    await expect(rows(page)).not.toHaveCount(3);
    await page.goForward();
    await expect(rows(page)).toHaveCount(3);
    await type(page, 'agent_registered').click();
    await expect(page).toHaveURL(/\?agent=COLLECT$/);
    // Edited in the middle, what is typed stays where it is typed.
    await agent(page).press('Home');
    await agent(page).press('ArrowRight');
    await agent(page).pressSequentially('xy', { delay: 30 });
    await expect(agent(page)).toHaveValue('CxyOLLECT');
    await agent(page).fill('');
    await expect(page).toHaveURL(/\/history$/);
});

test('says when nothing matches, and takes the filters off', async ({ page, console }) => {
    await open(page, console, '?type=nothing&agent=nobody');
    await expect(page.getByText('No events match')).toBeVisible();
    await expect.poll(() => fact(page)).toBe('No events');
    await expect(type(page, 'nothing')).toHaveAttribute('aria-pressed', 'true');
    await button(page, 'Clear filters').click();
    await expect(page).toHaveURL(/\/history$/);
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
        await open(page, console, '?agent=markup');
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
    await expect(page).toHaveURL(/\?agent=publisher$/);
    await expect(agent(page)).toHaveValue('publisher');
    await expect(row(page, 'collector')).toHaveCount(0);
    await expect(ready).toHaveAttribute('aria-expanded', 'true');
    await expect(button(page, 'Only this agent')).toBeFocused();
});

test.describe('while events arrive', () => {
    // A short window, so that there is something to scroll.
    test.use({ viewport: { width: 1280, height: 420 } });

    /** Scale, and wait until what it brings is in the list. */
    async function arrive(page: Page, console: Console, replicas: number) {
        const before = await held(page);
        await scale(console, replicas);
        await expect.poll(() => held(page), { timeout: 15_000 }).toBeGreaterThan(before);
        await page.waitForTimeout(2500);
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
        await page.setViewportSize({ width: 1280, height: 900 });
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
        await page.setViewportSize({ width: 1280, height: 900 });
        await open(page, console, '?type=agent_registered');
        await row(page, 'publisher started a replica').click();
        await arrive(page, console, 6);
        expect(await room(page)).not.toBe('');
        await agent(page).fill('nobody');
        await expect(page.getByText('No events match')).toBeInViewport();
        expect(await room(page)).toBe('');
    });

    test('keeps in place the row that a resize has moved', async ({ page, console }) => {
        await page.setViewportSize({ width: 800, height: 700 });
        await open(page, console);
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
    await open(page, console);
    // Among the oldest: far below the filters.
    await row(page, /publisher.*agent_registered/).click();
    await agent(page).scrollIntoViewIfNeeded();
    // A letter every name has: the open row stays far below.
    await agent(page).pressSequentially('l');
    await expect(row(page, 'INIT')).toHaveCount(0);
    await expect(agent(page)).toBeInViewport();
    await type(page, 'agent_started').scrollIntoViewIfNeeded();
    await type(page, 'agent_started').click();
    await expect(row(page, /publisher.*agent_registered/)).toHaveCount(0);
    await expect(type(page, 'agent_started')).toBeInViewport();
    // Its filter off again, the row is back as it was left.
    await type(page, 'agent_started').click();
    await type(page, 'agent_registered').scrollIntoViewIfNeeded();
    await type(page, 'agent_registered').click();
    await expect(row(page, /publisher.*agent_registered/)).toHaveAttribute('aria-expanded', 'true');
    await expect(type(page, 'agent_registered')).toBeInViewport();
});

test('keeps a chosen type when its last event is forgotten', async ({ page, console }) => {
    let later = false;
    await rewrite(page, data => {
        if (!later) return;
        data.now += 2 * DAY_S;
        data.events = [told(10_000, data.now, 'agent_ready', 'late')];
    });
    await open(page, console, '?type=agent_error');
    await expect(rows(page)).toHaveCount(1);
    await rows(page).click();
    await rows(page).focus();
    later = true;
    await expect(rows(page)).toHaveCount(0);
    await expect(page.getByText('No events match')).toBeVisible();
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

test('a phone has the filters first and nothing to scroll sideways', async ({ page, console }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, console);
    expect(await y(agent(page))).toBeLessThan(await y(rows(page).first()));
    expect(await y(types(page).last())).toBeLessThan(await y(rows(page).first()));
    await row(page, 'cleanup failed').click();
    expect(await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});
