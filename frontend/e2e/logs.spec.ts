import type { Page } from '@playwright/test';
import { complaints } from './complaints';
import { type Console, expect, test } from './server';

const REFUSED = 'The orchestrator does not allow logs: add it to its command permissions, or use '
    + 'the development preset. Lines are collected from the next start on.';
const EARLIER = 'The orchestrator is of an earlier version, which has no logs command: update it.';
const COLLECTED = 'Agents write here with self.logger. Lines from DEBUG up are collected';

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const box = (page: Page) => page.getByRole('log', { name: 'Lines' });
const line = (page: Page, text: string | RegExp) => box(page).locator('li', { hasText: text });
const counts = (page: Page) => page.getByTestId('counts');
const choice = (page: Page, name: string) => page.getByRole('combobox', { name, exact: true });
const level = (page: Page, name: string) =>
    page.getByRole('group', { name: 'Level' }).getByRole('button', { name, exact: true });
const search = (page: Page) => page.getByRole('textbox', { name: 'Text' });
const button = (page: Page, name: string | RegExp) =>
    page.getByRole('main').getByRole('button', { name, exact: true });
const link = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name });
/** How far the box is from the top, where the newest line is, in pixels. */
const fromTheTop = (page: Page) => box(page).evaluate(element => element.scrollTop);
const noSideways = (page: Page) => page.evaluate(
    () => document.documentElement.scrollWidth - innerWidth);
/** How far the lines can be moved sideways, in pixels. */
const sideways = (page: Page) => box(page).evaluate(
    element => element.scrollWidth - element.clientWidth);
/** How many lines were written, as it is said: the figures that roll are not for reading. */
const written = async (page: Page) => Number(
    await page.getByTestId('fact').locator('span').first().locator('span').first().innerText());
/** A colour of the design system, as the browser tells it. */
const colour = (page: Page, name: string) => page.evaluate(token => {
    const probe = document.body.appendChild(document.createElement('i'));
    probe.style.color = `var(--${token})`;
    const { color } = getComputedStyle(probe);
    probe.remove();
    return color;
}, name);

async function open(page: Page, console: Console, path = '/logs') {
    await page.goto(`${console.url}${path}`);
    await expect(heading(page)).toHaveText('Logs');
}

/** The paths asked for from now on that read the logs. */
function readings(page: Page): URL[] {
    const found: URL[] = [];
    page.on('request', request => {
        const url = new URL(request.url());
        if (url.pathname === '/api/logs') found.push(url);
    });
    return found;
}

test.describe('with an agent that writes', () => {
    test.use({ options: { extras: ['writer'] } });

    test('what the agents write, and where an error came from', async ({ page, console }) => {
        const found = complaints(page);
        await open(page, console);
        await expect(page).toHaveTitle('Logs | PyOrchestrate');
        await expect(link(page, 'Logs')).toHaveAttribute('aria-current', 'page');
        const failed = line(page, 'Lifecycle failed');
        await expect(failed).toHaveCount(1);
        await expect(failed).toContainText('ERROR');
        await expect(failed).toContainText('cleanup');
        await expect(failed).toContainText(/engine\.py:\d+ in execute\nRuntimeError: disk full/);
        await expect(failed.getByText('ERROR', { exact: true })).toHaveCSS('color', await colour(page, 'bad'));
        await expect(failed.locator('time')).toHaveText(/^\d\d:\d\d:\d\d\.\d{3}$/);
        await expect(counts(page)).toHaveText('1 error');
        await expect(choice(page, 'Agent')).toHaveCount(0);
        await page.waitForTimeout(1500);
        expect(found).toEqual([]);
    });

    test('every level has its look, in both themes', async ({ page, console }) => {
        await open(page, console);
        const levels = { INFO: 'info', SUCCESS: 'info', WARNING: 'warn', ERROR: 'bad' };
        for (const name of [...Object.keys(levels), 'CRITICAL']) {
            console.tell(`say ${name} told as ${name}`);
        }
        await expect(counts(page)).toHaveText('3 errors · 1 warning');
        const word = (name: string) => line(page, `told as ${name}`)
            .getByText(name, { exact: true });
        for (const colorScheme of ['light', 'dark'] as const) {
            await page.emulateMedia({ colorScheme });
            for (const [name, token] of Object.entries(levels)) {
                await expect(word(name)).toHaveCSS('color', await colour(page, token));
            }
            await expect(word('CRITICAL')).toHaveCSS('color', await colour(page, 'on-bad'));
            await expect(word('CRITICAL')).toHaveCSS('background-color', await colour(page, 'bad'));
            // The framework about itself steps back, what the agent says does not.
            await expect(line(page, 'Self configuration validated').first().locator('p'))
                .toHaveCSS('color', await colour(page, 'ink-soft'));
            await expect(line(page, 'told as INFO').locator('p'))
                .toHaveCSS('color', await colour(page, 'ink'));
        }
    });

    test('the lines are counted under the title, whatever the level', async ({ page, console }) => {
        await open(page, console, '/logs?workload=writer');
        await expect(line(page, 'Self configuration validated')).toHaveCount(1);
        await expect(counts(page)).toHaveText('No errors or warnings');
        const before = await box(page).locator('time').count();
        expect(await written(page)).toBe(before);
        console.tell('flood 12');
        await expect.poll(() => written(page)).toBe(before + 12);
        await level(page, 'Errors').click();
        await expect(page.getByText('No lines match')).toBeVisible();
        expect(await written(page)).toBe(before + 12);
    });

    test('a new line appears by itself, and an error is noticed', async ({ page, console }) => {
        await open(page, console);
        await expect(counts(page)).toHaveText('1 error');
        console.tell('say INFO Read 120 values');
        await expect(line(page, 'Read 120 values')).toBeInViewport();
        await expect(line(page, 'Read 120 values')).toContainText('writer');
        console.tell('say WARNING Slow answer');
        await expect(counts(page)).toHaveText('1 error · 1 warning');
        // Also while the page is held still.
        await button(page, 'Pause').click();
        console.tell('say ERROR Corrupted file: 12.csv');
        await expect(counts(page)).toHaveText('2 errors · 1 warning');
        await expect(page.getByRole('status').filter({ hasText: '2 errors' })).toHaveCount(1);
        await expect(line(page, 'Corrupted file')).toHaveCount(0);
        await button(page, '2 errors').click();
        await expect(page).toHaveURL(`${console.url}/logs?level=error`);
        await expect(level(page, 'Errors')).toHaveAttribute('aria-pressed', 'true');
        await expect(line(page, 'Read 120 values')).toHaveCount(0);
        await expect(box(page).locator('li')).toHaveCount(2);
        await expect(line(page, 'Corrupted file: 12.csv')).toBeInViewport();
        // The lines are not read out one by one.
        await expect(box(page)).toHaveAttribute('aria-live', 'off');
    });

    test('Pause holds the lines still, and says how many are new', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 100');
        await expect(line(page, /Line 100$/)).toBeInViewport();
        await button(page, 'Pause').click();
        await expect(button(page, 'Resume')).toBeFocused();
        const before = await box(page).evaluate(element => element.scrollTop);
        console.tell('flood 40');
        await expect(button(page, '40 new lines')).toBeFocused();
        expect(await box(page).evaluate(element => element.scrollTop)).toBe(before);
        await expect(line(page, /Line 40$/)).toHaveCount(1);
        await button(page, '40 new lines').click();
        await expect(line(page, /Line 40$/)).toHaveCount(2);
        await expect.poll(() => fromTheTop(page)).toBeLessThan(2);
        await expect(button(page, 'Pause')).toBeFocused();
        console.tell('say INFO after');
        await expect(line(page, 'after')).toBeInViewport();
    });

    test('to scroll down is to pause, with the wheel and with the keys', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 200');
        await expect(line(page, /Line 200$/)).toBeInViewport();
        await box(page).hover();
        await page.mouse.wheel(0, 300);
        await expect(button(page, 'Resume')).toBeVisible();
        console.tell('say INFO after');
        await expect(button(page, '1 new line')).toBeVisible();
        expect(await fromTheTop(page)).toBeGreaterThan(200);
        await button(page, '1 new line').click();
        await expect(line(page, 'after')).toBeInViewport();
        await box(page).focus();
        await page.keyboard.press('PageDown');
        await expect(button(page, 'Resume')).toBeVisible();
        await button(page, 'Resume').click();
        await expect.poll(() => fromTheTop(page)).toBeLessThan(2);
    });

    test('Resume goes to the top also while the lines still move', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 200');
        await expect(line(page, /Line 200$/)).toBeInViewport();
        for (let time = 0; time < 6; time += 1) {
            await box(page).focus();
            await page.keyboard.press('PageDown');
            // The key moves the box for a while, and this comes in the middle.
            await button(page, 'Resume').click();
            await page.waitForTimeout(600);
            expect(await fromTheTop(page)).toBeLessThan(2);
            await expect(button(page, 'Pause')).toBeVisible();
        }
    });

    test('to scroll down right after Resume is to pause again', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 200');
        await expect(line(page, /Line 200$/)).toBeInViewport();
        const again = [
            async () => { await box(page).hover(); await page.mouse.wheel(0, 300); },
            async () => { await box(page).focus(); await page.keyboard.press('PageDown'); },
        ];
        for (const scroll of again) {
            await button(page, 'Pause').click();
            await button(page, 'Resume').click();
            await scroll();
            await expect(button(page, 'Resume')).toBeVisible();
            await page.waitForTimeout(600);
            expect(await fromTheTop(page)).toBeGreaterThan(200);
            await button(page, 'Resume').click();
        }
    });

    test('to scroll down slowly is to pause too', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 200');
        await expect(line(page, /Line 200$/)).toBeInViewport();
        // As a light touch does, one pixel at a time.
        await box(page).evaluate(async element => {
            for (let step = 0; step < 100; step += 1) {
                element.scrollTop += 1;
                await new Promise(requestAnimationFrame);
            }
        });
        await expect(button(page, 'Resume')).toBeVisible();
        console.tell('say INFO after');
        await expect(button(page, '1 new line')).toBeVisible();
        expect(await fromTheTop(page)).toBeGreaterThan(90);
    });

    test('other filters let go of what was held still', async ({ page, console }) => {
        await open(page, console);
        // More than the first reading of any filters has.
        for (let time = 0; time < 2; time += 1) {
            console.tell('flood 900');
            await expect(line(page, /Line 900$/)).toHaveCount(time + 1);
        }
        await button(page, 'Pause').click();
        await button(page, '1 error').click();
        await expect(box(page).locator('li')).toHaveCount(1);
        await expect(button(page, 'Pause')).toBeVisible();
        await page.goBack();
        await expect(line(page, /Line 900$/)).not.toHaveCount(0);
        await expect(button(page, 'Pause')).toBeVisible();
        console.tell('say INFO after');
        await expect(line(page, 'after')).toBeInViewport();
    });

    test('what is held before the answer to other filters is not theirs', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 300');
        await expect(line(page, /Line 300$/)).toBeInViewport();
        let answer = () => {};
        const answered = new Promise<void>(done => { answer = done; });
        await page.route('**/api/logs?*level=ERROR*', async route => {
            await answered;
            await route.continue().catch(() => {});
        });
        await level(page, 'Errors').click();
        await button(page, 'Pause').click();
        await expect(button(page, 'Resume')).toBeVisible();
        // Still those of before, which are not told as if they were the errors.
        await expect(line(page, /Line 300$/)).toHaveCount(1);
        await expect(page.locator('[data-waiting]')).toHaveCount(1);
        answer();
        await expect(box(page).locator('li')).toHaveCount(1);
        await expect(button(page, 'Pause')).toBeVisible();
        await expect(page.locator('[data-waiting]')).toHaveCount(0);
    });

    test('while the logs alone cannot be read, the page says so', async ({ page, console }) => {
        await open(page, console);
        console.tell('flood 100');
        await expect(line(page, /Line 100$/)).toBeInViewport();
        const words = 'The logs cannot be read now';
        for (const status of [500, 503]) {
            await button(page, 'Pause').click();
            await page.route('**/api/logs*', route => route.fulfill(
                { status, json: { detail: 'Communication error' } }));
            await expect(page.getByText(words)).toBeVisible();
            await expect(page.getByText('Communication error')).toBeVisible();
            // The lines stay, and so does the pause.
            await expect(line(page, /Line 100$/)).toHaveCount(1);
            await expect(page.locator('[data-waiting]')).toHaveCount(1);
            await page.unroute('**/api/logs*');
            await expect(page.getByText(words)).toHaveCount(0, { timeout: 12_000 });
            await expect(page.locator('[data-waiting]')).toHaveCount(0);
            await button(page, 'Resume').click();
        }
    });

    test('a list that was empty stays at the top as well', async ({ page, console }) => {
        await open(page, console, '/logs?text=nothing+like+it');
        console.tell('flood 100');
        await expect(page.getByText('No lines match')).toBeVisible();
        await button(page, 'Clear filters').click();
        await expect(line(page, /Line 100$/)).toBeInViewport();
        await page.setViewportSize({ width: 1280, height: 620 });
        await expect(line(page, /Line 100$/)).toBeInViewport({ ratio: 1 });
        await expect.poll(() => fromTheTop(page)).toBeLessThan(2);
    });

    test('lines are copied as lines', async ({ page, console }) => {
        await open(page, console);
        console.tell('say INFO Read 120 values');
        console.tell('say WARNING Slow answer');
        await expect(line(page, 'Slow answer')).toHaveCount(1);
        const copied = (from: string, to: string) => box(page).evaluate((element, [first, last]) => {
            const find = (text: string) => [...element.querySelectorAll('li')]
                .find(item => item.textContent!.includes(text))!;
            const range = document.createRange();
            range.setStart(find(first!), 0);
            range.setEnd(find(last!), find(last!).childNodes.length);
            getSelection()!.removeAllRanges();
            getSelection()!.addRange(range);
            const event = new ClipboardEvent('copy',
                { clipboardData: new DataTransfer(), bubbles: true, cancelable: true });
            find(first!).dispatchEvent(event);
            return { text: event.clipboardData!.getData('text/plain'), ours: event.defaultPrevented };
        }, [from, to]);
        const { text } = await copied('Slow answer', 'Read 120 values');
        expect(text).toMatch(
            /^\d\d:\d\d:\d\d\.\d{3} WARNING writer Slow answer\n\d\d:\d\d:\d\d\.\d{3} INFO writer Read 120 values$/);
        // Part of one message is copied as it is.
        const part = await line(page, 'Slow answer').locator('p').first().evaluate(element => {
            getSelection()!.selectAllChildren(element);
            const event = new ClipboardEvent('copy',
                { clipboardData: new DataTransfer(), bubbles: true, cancelable: true });
            element.dispatchEvent(event);
            return event.defaultPrevented;
        });
        expect(part).toBe(false);
    });

    test('it stays at the top by itself, whatever comes', async ({ page, console }) => {
        await open(page, console);
        for (const command of ['flood 50', 'long 5000', 'flood 1500', 'say ERROR no', 'flood 700']) {
            console.tell(command);
            await page.waitForTimeout(700);
        }
        await page.setViewportSize({ width: 760, height: 620 });
        await page.waitForTimeout(1500);
        await expect(button(page, 'Pause')).toBeVisible();
        expect(await fromTheTop(page)).toBeLessThan(2);
        await expect(line(page, /Line 700$/).first()).toBeInViewport();
    });

    test('the filters are in the address', async ({ page, console }) => {
        await open(page, console, '/logs?workload=writer&level=warning&text=late');
        console.tell('say INFO too late');
        console.tell('say WARNING an early one');
        console.tell('say WARNING rather late');
        const chosen = async () => {
            await expect(choice(page, 'Workload')).toHaveValue('writer');
            await expect(level(page, 'Warnings')).toHaveAttribute('aria-pressed', 'true');
            await expect(search(page)).toHaveValue('late');
            await expect(box(page).locator('li')).toHaveCount(1);
            await expect(line(page, 'rather late')).toHaveCount(1);
        };
        await chosen();
        await page.reload();
        await chosen();
        await level(page, 'All').click();
        await expect(page).toHaveURL(`${console.url}/logs?workload=writer&text=late`);
        await expect(line(page, 'too late')).toHaveCount(1);
        await page.goBack();
        await chosen();
        await choice(page, 'Agent').selectOption('writer');
        await expect(page).toHaveURL(/agent=writer/);
        await choice(page, 'Workload').selectOption('collector');
        await expect(page).toHaveURL(`${console.url}/logs?workload=collector&level=warning&text=late`);
        await expect(choice(page, 'Agent')).toHaveValue('');
        await expect(choice(page, 'Agent').locator('option')).toHaveCount(4);
    });

    test('the text is asked for once it is written', async ({ page, console }) => {
        await open(page, console);
        await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
        const asked = readings(page);
        await search(page).pressSequentially('disk ', { delay: 40 });
        await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
        await expect(page).toHaveURL(`${console.url}/logs?text=disk+`);
        await expect(box(page).locator('li')).toHaveCount(1);
        const values = new Set(asked.map(url => url.searchParams.get('text')).filter(Boolean));
        expect([...values]).toEqual(['disk ']);
        // What was typed goes with another choice, also when made at once.
        await search(page).fill('no such text');
        await level(page, 'Errors').click();
        await expect(page).toHaveURL(`${console.url}/logs?level=error&text=no+such+text`);
        await expect(page.getByText('No lines match')).toBeVisible();
        await button(page, 'Clear filters').click();
        await expect(page).toHaveURL(`${console.url}/logs`);
        await expect(search(page)).toHaveValue('');
        await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
        await expect(heading(page)).toBeFocused();
    });

    test('what is missing stands where it is missing', async ({ page, console }) => {
        await open(page, console, '/logs?workload=writer');
        await expect(line(page, 'Self configuration validated')).toHaveCount(1);
        console.tell('flood 3000');
        const told = () => box(page).locator('li').evaluateAll(items => {
            const texts = items.map(item => item.textContent ?? '');
            const skipped = texts.map(text => /^(\d+) lines? skipped$/.exec(text)?.[1] ?? '0');
            return texts.filter(text => /Line \d+$/.test(text)).length
                + skipped.reduce((sum, count) => sum + Number(count), 0);
        });
        await expect.poll(told).toBe(3000);
        await expect(line(page, /lines skipped$/)).not.toHaveCount(0);
        console.tell('lose 340');
        await expect(line(page, '340 lines of writer not received')).toBeInViewport();
        const added = line(page, 'The last lines were not received');
        await expect(added).toContainText('Added by the orchestrator');
        await expect(counts(page)).toHaveText('1 warning');
    });

    test('no line can break the page', async ({ page, console }) => {
        await page.setViewportSize({ width: 375, height: 667 });
        const found = complaints(page);
        await open(page, console);
        console.tell('say INFO <img src=x onerror=alert(1)>');
        await expect(line(page, '<img src=x onerror=alert(1)>')).toHaveCount(1);
        await expect(box(page).locator('img')).toHaveCount(0);
        console.tell('long 9000');
        await expect(line(page, 'Shortened. The log file, if it is on, has all of it')).toHaveCount(1);
        console.tell('say INFO the last one');
        await expect(line(page, 'the last one').locator('p')).toBeInViewport({ ratio: 1 });
        // The lines go sideways, and not the page.
        expect(await noSideways(page)).toBe(0);
        expect(await sideways(page)).toBeGreaterThan(0);
        expect(found).toEqual([]);
    });

    test('on a phone a line is one row, and the lines go sideways', async ({ page, console }) => {
        await page.setViewportSize({ width: 375, height: 667 });
        await open(page, console);
        const long = `${'word '.repeat(30)}end`;
        console.tell(`say INFO ${long}`);
        const message = line(page, long).locator('p');
        const time = line(page, long).locator('time');
        await expect(message).toBeAttached();
        const height = async (item: typeof time) => (await item.boundingBox())!.height;
        expect(await height(message)).toBe(await height(time));
        expect(await sideways(page)).toBeGreaterThan(0);
        // What the colour says is not written too.
        const word = line(page, long).getByText('INFO', { exact: true });
        expect((await word.locator('..').boundingBox())!.width).toBeLessThanOrEqual(1);
        // Moved sideways, it still follows the newest line.
        await box(page).evaluate(element => { element.scrollLeft = 200; });
        console.tell('say INFO one more');
        await expect(line(page, 'one more')).toHaveCount(1);
        await expect.poll(() => fromTheTop(page)).toBeLessThanOrEqual(1);
        await expect(button(page, 'Pause')).toBeVisible();
        expect(await box(page).evaluate(element => element.scrollLeft)).toBe(200);
    });

    test('on a phone the agent is named only among others', async ({ page, console }) => {
        await page.setViewportSize({ width: 375, height: 667 });
        const nameWidth = async () => (await line(page, 'Self configuration validated')
            .locator('span[title="writer"]').locator('..').boundingBox())!.width;
        await open(page, console);
        await expect(line(page, 'cleanup').first()).toBeAttached();
        expect(await nameWidth()).toBeGreaterThan(1);
        await open(page, console, '/logs?agent=writer');
        await expect(line(page, 'cleanup')).toHaveCount(0);
        expect(await nameWidth()).toBeLessThanOrEqual(1);
    });

    test('nothing but this page reads the logs', async ({ page, console }) => {
        const asked = readings(page);
        await page.goto(`${console.url}/?range=1h`);
        await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
        await page.waitForTimeout(1500);
        expect(asked).toEqual([]);
        await link(page, 'Logs').click();
        await expect.poll(() => asked.length).toBeGreaterThan(1);
        await link(page, 'Overview').click();
        await expect(page).toHaveURL(`${console.url}/?range=1h`);
        // The address changes first: until its page goes, the logs may be read once more.
        await expect(heading(page)).toHaveText('Overview');
        const before = asked.length;
        await page.waitForTimeout(2500);
        expect(asked.length).toBe(before);
    });

    test('without an answer the lines stay, and a new start is told', async ({ page, console }) => {
        await open(page, console);
        console.tell('say INFO from before');
        await expect(line(page, 'from before')).toHaveCount(1);
        await console.stopEngine();
        await expect(page.getByText('The orchestrator is not answering'))
            .toBeVisible({ timeout: 15_000 });
        await expect(page.locator('[data-stale]').locator(box(page))).toHaveCount(1);
        await expect(line(page, 'from before')).toHaveCount(1);
        // Other filters do not empty the page: they are read once it answers.
        await level(page, 'Errors').click();
        await page.waitForTimeout(1500);
        await expect(line(page, 'from before')).toHaveCount(1);
        await level(page, 'All').click();
        await console.startEngine();
        const again = 'The orchestrator was started again. The lines from before are only in the log files, if they are on';
        await expect(line(page, 'from before')).toHaveCount(0, { timeout: 20_000 });
        await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
        await console.startEngine();
        await expect(box(page).getByText(again)).toHaveCount(1, { timeout: 20_000 });
        await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
    });
});

test.describe('the names of the agents', () => {
    test.use({ options: { extras: ['long', 'crew'] } });

    test('a long one is cut, and widens nothing', async ({ page, console }) => {
        await page.setViewportSize({ width: 375, height: 667 });
        await open(page, console);
        const long = page.locator(`span[title*="${'e'.repeat(120)}"]`);
        const named = page.getByRole('log').locator('li').filter({ has: long }).first();
        await expect(named).toBeAttached();
        expect(await noSideways(page)).toBe(0);
        const name = await named.locator('span[title]').boundingBox();
        expect(name!.width).toBeLessThanOrEqual(0.4 * 375);
    });

    test('the agents of a pool are told apart, and go with its workload', async ({ page, console }) => {
        await open(page, console, '/logs?workload=crew');
        await expect(line(page, 'crew/worker').first()).toBeAttached();
        await open(page, console, '/logs?agent=crew%2Fworker');
        await expect(line(page, 'crew/worker').first()).toBeAttached();
        await expect(choice(page, 'Agent')).toHaveValue('crew/worker');
        await expect(line(page, 'orchestrator_config')).toHaveCount(0);
    });
});

test.describe('without workloads', () => {
    test.use({ options: { empty: true } });

    test('there are no lines yet', async ({ page, console }) => {
        const found = complaints(page);
        await open(page, console);
        await expect(page.getByText('No lines yet')).toBeVisible();
        await expect(page.getByText(COLLECTED)).toBeVisible();
        expect(await written(page)).toBe(0);
        await expect(counts(page)).toHaveCount(0);
        await expect(button(page, 'Clear filters')).toHaveCount(0);
        expect(found).toEqual([]);
    });
});

test('an agent whose lines are not kept', async ({ page, console }) => {
    await open(page, console, '/logs?agent=collector-gone');
    await expect(page.getByText('No lines of collector-gone are kept')).toBeVisible();
    await expect(page.getByText('Those of an agent that ended a while ago are only in its log file, if it is on'))
        .toBeVisible();
    await expect(choice(page, 'Agent')).toHaveValue('collector-gone');
    // The control goes with its filter, and leaves the focus to the title.
    await choice(page, 'Agent').focus();
    await choice(page, 'Agent').selectOption('All agents');
    await expect(page).toHaveURL(`${console.url}/logs`);
    await expect(choice(page, 'Agent')).toHaveCount(0);
    await expect(heading(page)).toBeFocused();
    await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
});

test.describe('where the logs are not allowed', () => {
    test.use({ options: { commands: 'commands,ps,stats,history,list_workloads' } });

    test('the page says what to allow, and the others work', async ({ page, console }) => {
        await open(page, console);
        await expect(page.getByText('The logs cannot be shown')).toBeVisible();
        await expect(page.getByText(REFUSED)).toBeVisible();
        await expect(box(page)).toHaveCount(0);
        await expect(button(page, 'Pause')).toHaveCount(0);
        // Asked again, it does not flicker.
        await page.route('**/api/logs*', () => {});
        await page.waitForRequest('**/api/logs*');
        await expect(page.getByText(REFUSED)).toBeVisible();
        await link(page, 'Overview').click();
        await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
    });
});

test('an earlier orchestrator is to be updated', async ({ page, console }) => {
    await page.route('**/api/logs*', route => route.fulfill(
        { status: 501, json: { detail: EARLIER } }));
    await open(page, console);
    await expect(page.getByText(EARLIER)).toBeVisible();
});

for (const [name, width, height] of [
    ['a phone', 375, 667], ['a phone on its side', 740, 375],
] as const) {
    test(`on ${name} the lines have the screen, and the menu is above`, async ({ page, console }) => {
        await page.setViewportSize({ width, height });
        await page.goto(console.url);
        await link(page, 'Logs').click();
        // On top, whole or not: a long line goes on to the side.
        await expect(box(page).locator('li').first()).toBeInViewport();
        await expect.poll(() => fromTheTop(page)).toBeLessThanOrEqual(1);
        await expect(heading(page)).toBeInViewport({ ratio: 1 });
        await expect(button(page, 'Pause')).toBeInViewport({ ratio: 1 });
        await expect(link(page, 'Overview')).not.toBeInViewport();
        // What is written in the field fits in it.
        expect(await search(page).evaluate((field: HTMLInputElement) => {
            const style = getComputedStyle(field);
            const pen = document.createElement('canvas').getContext('2d')!;
            pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
            const room = field.getBoundingClientRect().width
                - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
            return room - pen.measureText(field.placeholder).width;
        })).toBeGreaterThanOrEqual(0);
        const share = await box(page).evaluate(item => item.clientHeight / innerHeight);
        expect(share).toBeGreaterThan(height > 600 ? 0.6 : 0.45);
        // The menu is one scroll away, and what is below is still the top.
        await page.evaluate(() => scrollTo(0, 0));
        await expect(link(page, 'Overview')).toBeInViewport({ ratio: 1 });
        await link(page, 'History').click();
        await expect(heading(page)).toHaveText('History');
        await expect(heading(page)).toBeInViewport();
    });
}

test('where there is room each line is on one row, and all is in sight', async ({ page, console }) => {
    const rowsOf = () => line(page, 'Lifecycle failed').evaluate(item => new Set(
        [...item.children].map(child => Math.round(child.getBoundingClientRect().top))).size);
    await page.setViewportSize({ width: 768, height: 900 });
    await open(page, console);
    await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
    expect(await rowsOf()).toBe(1);
    // Each name stands over its column.
    const columns = page.getByTestId('columns').locator('span');
    await expect(columns).toHaveText(['Time', 'Level', 'Agent', 'Message']);
    const lefts = (items: Element[]) => items.map(item => Math.round(item.getBoundingClientRect().x));
    expect(await columns.evaluateAll(lefts))
        .toEqual(await line(page, 'Lifecycle failed').locator(':scope > *').evaluateAll(lefts));
    for (const shown of [link(page, 'Overview'), heading(page), box(page).locator('li').first()]) {
        await expect(shown).toBeInViewport({ ratio: 1 });
    }
    expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)).toBe(0);
    // On a phone too, with the message beside the time.
    await page.setViewportSize({ width: 600, height: 900 });
    await expect(page.getByTestId('columns')).toBeHidden();
    const failed = line(page, 'Lifecycle failed');
    const time = await failed.locator('time').boundingBox();
    const message = await failed.locator('p').first().boundingBox();
    expect(Math.abs(time!.y - message!.y)).toBeLessThan(2);
    expect(message!.x).toBeGreaterThan(time!.x);
});

test('in the dark, on a phone, without movement', async ({ page, console }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    const found = complaints(page);
    await open(page, console);
    await expect(line(page, 'Lifecycle failed')).toHaveCount(1);
    // On top, whole or not: a long line goes on to the side.
    await expect(box(page).locator('li').first()).toBeInViewport();
    await expect.poll(() => fromTheTop(page)).toBeLessThanOrEqual(1);
    expect(await noSideways(page)).toBe(0);
    await expect(line(page, 'Lifecycle failed').getByText('ERROR', { exact: true }))
        .toHaveCSS('color', await colour(page, 'bad'));
    await page.waitForTimeout(1200);
    expect(found).toEqual([]);
});
