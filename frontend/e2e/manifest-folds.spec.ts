// A resource is one line, which says what the draft makes of it and opens it in its place.
import type { Locator, Page } from '@playwright/test';
import {
    applyButton, changes, discard, discardButton, expect, field, holdDrafts, line, LONG,
    openAdder, press, preview, set, stays, test, typeOver, visit, yaml,
} from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({
    options: { server: ['--allow-control'], program: LONG },
    viewport: { width: 1280, height: 900 },
});

const INTERVAL = 'temp-disk execution_interval';

const entry = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'On this page' })
        .getByRole('button', { name: new RegExp(`^${name}( |$)`) });
const top = async (of: Locator) => (await of.boundingBox())!.y;

const expectOpen = (of: Locator, open = true) =>
    expect(of).toHaveAttribute('aria-expanded', String(open));
/** What is beside the name, as it is said with it. */
const expectSaid = (of: Locator, words: string | RegExp) =>
    expect(of).toHaveAccessibleDescription(words);

/** At the top of the window, or as near as the end of the page lets it, with the focus. */
async function expectArrived(page: Page, name: string, within?: string) {
    const button = line(page, name, within);
    await expectOpen(button);
    await expect(button.locator('..')).toBeFocused();
    await expect.poll(async () => {
        const isAtEnd = await page.evaluate(() =>
            scrollY + innerHeight >= document.documentElement.scrollHeight - 2);
        return isAtEnd || await top(button) < 60;
    }, 'on top').toBe(true);
    await expect(button).toBeInViewport();
}

test('every resource is one line that says what it is', async ({ page, console }) => {
    await visit(page, console);
    const lines = page.getByRole('main').getByRole('heading', { level: 3 }).getByRole('button');
    await expect(lines).toHaveCount(19);
    await expect(page.getByRole('button', { expanded: true })).toHaveCount(0);
    await expect(field(page, 'system-disk replicas')).toBeHidden();
    // The sections stay open, with the field that is of no resource.
    await expect(field(page, 'Worker slots')).toBeVisible();

    await expectSaid(line(page, 'system-disk', 'Deployments'),
        'DiskMonitor ×1 path /, execution_interval 5.0, min_free_percent from ConfigMap disk-defaults');
    await expectSaid(line(page, 'disk-01'), 'DiskMonitor ×0');
    await expectSaid(line(page, 'disk-defaults'), 'min_free_percent 10.0');
    await expectSaid(line(page, 'temp-disk', 'Services'), 'temp-disk');
    await expectSaid(line(page, '/disk/temp'), 'temp-disk status()');
});

test('several can be open, and the YAML in between closes none', async ({ page, console }) => {
    await visit(page, console);
    for (const name of ['disk-02', 'disk-04']) await line(page, name).click();
    await expect(field(page, 'disk-02 replicas')).toBeVisible();
    await expect(field(page, 'disk-04 replicas')).toBeVisible();
    await press(page, 'YAML');
    await expect(yaml(page)).toBeVisible();
    await press(page, 'Form');
    await expect(field(page, 'disk-02 replicas')).toBeVisible();
    await expect(field(page, 'disk-04 replicas')).toBeVisible();
    await line(page, 'disk-02').click();
    await expect(field(page, 'disk-02 replicas')).toBeHidden();
    await expect(field(page, 'disk-04 replicas')).toBeVisible();
});

test('with the keys', async ({ page, console }) => {
    await visit(page, console);
    await page.getByRole('button', { name: 'YAML', exact: true }).focus();
    const [first, second] = [line(page, 'system-disk', 'Deployments'),
        line(page, 'temp-disk', 'Deployments')];
    await page.keyboard.press('Tab');
    await expect(first).toBeFocused();
    // Nothing of what is closed gets the focus.
    await page.keyboard.press('Tab');
    await expect(second).toBeFocused();
    await page.keyboard.press('Enter');
    await expectOpen(second);
    await expect(second).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(field(page, 'temp-disk description')).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Space');
    await expectOpen(second, false);
    await page.keyboard.press('Tab');
    await expect(line(page, 'disk-01')).toBeFocused();
});

test('the line follows the draft, and says what it does to it', async ({ page, console }) => {
    await visit(page, console);
    await line(page, 'disk-03').click();
    await set(page, 'disk-03 replicas', '2');
    await set(page, 'disk-03 path', '/var');
    await line(page, 'disk-03').click();
    await expectSaid(line(page, 'disk-03'), 'DiskMonitor ×2 path /var Edited');
    await discard(page);
    await expectSaid(line(page, 'disk-03'), 'DiskMonitor ×0');
});

test('a refused value opens its resource, which can be closed again', async ({ page, console }) => {
    await visit(page, console);
    const button = line(page, 'temp-disk', 'Deployments');
    await button.click();
    await typeOver(page, INTERVAL, '[1');
    // It leaves the field, which sends what is in it, and closes the resource.
    await button.click();
    await expect(field(page, INTERVAL)).toHaveAttribute('aria-invalid', 'true');
    await expectOpen(button);
    await expect(field(page, INTERVAL)).toHaveValue('[1');

    await button.click();
    await expectSaid(button, /Refused$/);
    await stays(page, async () => await button.getAttribute('aria-expanded') === 'false');
    // Also when the field is left once more, which sends it again.
    await button.click();
    await expect(field(page, INTERVAL)).toHaveValue('[1');
    await field(page, INTERVAL).focus();
    const answered = page.waitForResponse('**/api/manifest/draft');
    await button.click();
    await answered;
    await stays(page, async () => await button.getAttribute('aria-expanded') === 'false');
});

test('one that opens by itself does not move the field in use', async ({ page, console }) => {
    await visit(page, console);
    await line(page, 'disk-02').click();
    const above = line(page, 'temp-disk', 'Deployments');
    await above.click();
    await typeOver(page, INTERVAL, '[1');
    const release = await holdDrafts(page);
    await above.click();
    await field(page, 'disk-02 path').click();
    await expectOpen(above, false);
    const before = await top(field(page, 'disk-02 path'));
    release();
    await expectOpen(above);
    expect(Math.abs(await top(field(page, 'disk-02 path')) - before)).toBeLessThan(2);
});

test('closed, it keeps what is written in it', async ({ page, console }) => {
    await visit(page, console);
    const [disk, map] = [line(page, 'disk-01'), line(page, 'disk-defaults')];
    await map.click();
    await openAdder(page, 'Add value to disk-defaults');
    await field(page, 'New key of disk-defaults').fill('half');
    await map.click();
    await expect(field(page, 'New key of disk-defaults')).toBeHidden();
    await map.click();
    await expect(field(page, 'New key of disk-defaults')).toHaveValue('half');

    // On its way, and not in the draft yet.
    const release = await holdDrafts(page);
    await disk.click();
    await typeOver(page, 'disk-01 replicas', '7');
    await disk.click();
    await expectOpen(disk, false);
    await disk.click();
    await expect(field(page, 'disk-01 replicas')).toHaveValue('7');
    release();
    await expectSaid(disk, 'DiskMonitor ×7 Edited');
    await expect(field(page, 'disk-01 replicas')).toHaveValue('7');
});

test('a jump opens what it goes to', async ({ page, console }) => {
    await visit(page, console);
    await entry(page, 'disk-11').click();
    await expectArrived(page, 'disk-11');
    await set(page, 'disk-11 replicas', '1');
    await line(page, 'disk-11').click();
    // Close to the end of the page, which is farther down once it is open.
    await entry(page, 'Services').click();
    await entry(page, 'system-disk').click();
    await expectArrived(page, 'system-disk', 'Services');
    // And from the changes.
    await preview(page);
    await changes(page).getByRole('button', { name: 'disk-11', exact: true }).click();
    await expectArrived(page, 'disk-11');
    await expect(field(page, 'disk-11 replicas')).toBeInViewport();
});

test('what the form adds is open, and what the YAML does is not', async ({ page, console }) => {
    await visit(page, console);
    await openAdder(page, 'Add Deployment');
    await field(page, 'New Deployment name').fill('more');
    await press(page, 'Add Deployment');
    await expectOpen(line(page, 'more'));
    await expect(field(page, 'more replicas')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Add Deployment' })).toBeFocused();
    await openAdder(page, 'Add Route');
    await field(page, 'New Route path').fill('/more');
    await press(page, 'Add Route');
    await expectOpen(line(page, '/more'));
    await expectSaid(line(page, '/more'), 'system-disk no capabilities Added');
    await expect(page.getByRole('button', { expanded: true })).toHaveCount(2);

    await press(page, 'YAML');
    const text = await yaml(page).inputValue();
    await yaml(page).fill(text.replace('deployments:\n',
        'deployments:\n  written:\n    agent: DiskMonitor\n    replicas: 0\n'));
    await press(page, 'Form');
    await expectSaid(line(page, 'written'), 'DiskMonitor ×0 Added');
    await expectOpen(line(page, 'written'), false);
    await expectOpen(line(page, 'more'));
});

test('it opens also while the form cannot be used', async ({ page, console }) => {
    await visit(page, console);
    const replicas = field(page, 'disk-01 replicas');
    const tryIt = async () => {
        await line(page, 'disk-01').click();
        await expect(replicas).toBeVisible();
        await expect(replicas).toBeDisabled();
        await expect(page.getByRole('button', { name: 'Remove Deployment disk-01' })).toBeDisabled();
        await line(page, 'disk-01').click();
        await expect(replicas).toBeHidden();
    };
    await press(page, 'YAML');
    await yaml(page).fill('version: [');
    await press(page, 'Form');
    await expect(field(page, 'Worker slots')).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Add Deployment' })).toBeDisabled();
    await tryIt();
    await discard(page);

    await line(page, 'disk-02').click();
    await set(page, 'disk-02 path', '/var');
    await preview(page);
    let release = () => {};
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/manifest/apply', async route => {
        await gate;
        await route.continue();
    });
    await applyButton(page).click();
    await expect(field(page, 'Worker slots')).toBeDisabled();
    await tryIt();
    release();
    await expect(field(page, 'Worker slots')).toBeEnabled();
    await expect(discardButton(page)).toBeHidden();
    await expectSaid(line(page, 'disk-02'), 'DiskMonitor ×0 path /var');
});

test('closed at the end of the page, its line stays under the pointer', async ({ page, console }) => {
    await visit(page, console);
    const last = line(page, '/disk/temp');
    for (const name of ['/disk/system', '/disk/temp']) await line(page, name).click();
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    const height = () => page.evaluate(() => document.documentElement.scrollHeight);
    const [before, tall] = [await top(last), await height()];
    await last.click();
    await expectOpen(last, false);
    expect(Math.abs(await top(last) - before)).toBeLessThan(2);
    // The room made for it goes once it is out of sight.
    await page.evaluate(() => scrollTo(0, 0));
    await expect.poll(height).toBeLessThan(tall - 100);
});

test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 844 } });

    test('the menu opens what it goes to, and nothing is wider than the page', async ({
        page, console,
    }) => {
        await visit(page, console);
        await page.getByRole('combobox', { name: 'Go to' }).selectOption('disk-09');
        await expectOpen(line(page, 'disk-09'));
        await expect(page.getByRole('heading', { name: 'disk-09', exact: true })).toBeFocused();
        // Under the bar with the menu.
        await expect.poll(async () => await top(line(page, 'disk-09'))).toBeLessThan(90);
        await line(page, 'system-disk', 'Deployments').click();
        const { wide, room } = await page.evaluate(() => ({
            wide: document.documentElement.scrollWidth, room: innerWidth,
        }));
        expect(wide).toBeLessThanOrEqual(room);
    });
});
