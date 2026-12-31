// What the agents report of their work, on the page of their workload.
import type { Page } from '@playwright/test';
import { complaints } from './complaints';
import { expect, test } from './server';

const table = (page: Page) => page.getByRole('table', { name: 'Reported state' });
const section = (page: Page) => page.getByRole('region', { name: 'Reported state' });
const rows = (page: Page) => table(page).locator('tbody tr');

test.describe('agents that report a state', () => {
    test.use({ options: { extras: ['reporting'] } });

    test('show it, one row for each replica', async ({ page, console }) => {
        const found = complaints(page);
        await page.goto(`${console.url}/workloads/queue`);
        await expect(rows(page)).toHaveCount(2);
        await expect(table(page).locator('thead th')).toHaveText([
            'Name', 'pendingMessages waiting in the queue', 'processed', 'phase', 'last_error',
            'Reported',
        ]);
        for (const row of await rows(page).all()) {
            await expect(row.locator('td')).toHaveText(
                ['42', '18,204', 'busy', 'null', /^(Now|\d+ s ago)$/]);
        }
        const name = await rows(page).nth(1).getByRole('rowheader').getAttribute('aria-label');
        await rows(page).nth(1).getByRole('link', { name: `Logs of ${name}` }).click();
        await expect(page).toHaveURL(`${console.url}/logs?agent=${name}`);
        expect(found).toEqual([]);
    });

    test('say what a field means only when asked', async ({ page, console }) => {
        const found = complaints(page);
        await page.goto(`${console.url}/workloads/queue`);
        const word = table(page).getByRole('button', { name: 'pending' });
        const meaning = page.getByRole('tooltip');
        await expect(word).toHaveAccessibleDescription('Messages waiting in the queue');
        await expect(table(page).getByRole('button')).toHaveCount(1);
        await expect(meaning).toHaveCount(0);

        await word.hover();
        await expect(meaning).toHaveText('Messages waiting in the queue');
        // On the way to the text, and on it, it stays.
        const box = (await meaning.boundingBox())!;
        await page.mouse.move(box.x + 20, box.y + box.height + 4);
        await page.mouse.move(box.x + 20, box.y + 10);
        await expect(meaning).toBeVisible();
        await page.mouse.move(0, 0);
        await expect(meaning).toHaveCount(0);

        await word.focus();
        await expect(meaning).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(meaning).toHaveCount(0);
        expect(found).toEqual([]);
    });

    test('start where the replicas do, and end there', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/lone`);
        await expect(rows(page)).toHaveCount(1);
        const ends = (name: string) => page.getByRole('table', { name })
            .locator('thead th').evaluateAll(cells => {
                const [first, last] = [cells[0]!, cells.at(-1)!];
                return [first.getBoundingClientRect().left, last.getBoundingClientRect().right]
                    .map(Math.round);
            });
        expect(await ends('Reported state')).toEqual(await ends('Replicas'));
    });

    test('fit the page, without a figure on two lines', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/queue`);
        await expect(rows(page)).toHaveCount(2);
        const { hidden, heights } = await table(page).evaluate(element => ({
            hidden: element.parentElement!.scrollWidth - element.parentElement!.clientWidth,
            heights: [...element.querySelectorAll('tbody tr')].map(row => row.clientHeight),
        }));
        expect(hidden).toBe(0);
        expect(Math.max(...heights)).toBeLessThan(60);
    });

    test('leave it after a failure, marked as ended', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/audit`);
        await expect(page.getByTestId('fact')).toHaveText('Failed');
        // No replica is left: only what it said.
        await expect(page.getByRole('heading', { name: 'Running now' })).toHaveCount(0);
        await expect(rows(page).locator('td')).toHaveText(
            ['7', '1,200', 'idle', '<b>disk full</b>', /, ended$/]);
    });

    test('fit a phone: the table scrolls, not the page', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.goto(`${console.url}/workloads/queue`);
        await expect(rows(page)).toHaveCount(2);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    });

    test.describe('on a touch screen', () => {
        test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

        test('say what a field means at a tap, inside the window', async ({ page, console }) => {
            await page.goto(`${console.url}/workloads/queue`);
            await table(page).getByRole('button', { name: 'pending' }).tap();
            const meaning = page.getByRole('tooltip');
            await expect(meaning).toBeVisible();
            const { x, width } = (await meaning.boundingBox())!;
            expect(x).toBeGreaterThanOrEqual(0);
            expect(x + width).toBeLessThanOrEqual(390);
            await page.getByRole('heading', { name: 'Replicas' }).tap();
            await expect(meaning).toHaveCount(0);
        });
    });

    test('a workload that reports nothing has no such section', async ({ page, console }) => {
        const answered = page.waitForResponse('**/api/reported-state');
        await page.goto(`${console.url}/workloads/collector`);
        expect((await answered).status()).toBe(200);
        await expect(page.getByRole('heading', { name: 'Replicas' })).toBeVisible();
        await expect(section(page)).toHaveCount(0);
    });
});

test.describe('where it is not allowed', () => {
    test.use({ options: { commands: 'commands,ps,stats,history,list_workloads' } });

    test('the section says what to do, and the page goes on', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/collector`);
        await expect(section(page)).toContainText('The orchestrator does not allow '
            + 'reported_state: add it to its command permissions.');
        await expect(table(page)).toHaveCount(0);
        await expect(page.getByTestId('fact')).toContainText('ready');
    });
});
