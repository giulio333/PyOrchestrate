import type { Page } from '@playwright/test';
import { complaints } from './complaints';
import { expect, test } from './server';

const link = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name });

test('the overview shows the header, with nothing to complain about', async ({ page, console }) => {
    const found = complaints(page);
    await page.goto(console.url);
    const header = page.getByRole('banner');
    await expect(header.getByRole('link', { name: 'PyOrchestrate, overview' })).toBeVisible();
    await expect(header.getByRole('navigation').getByRole('link'))
        .toHaveText(['Overview', 'Map', 'Agents', 'History', 'Logs', 'Manifest']);
    await expect(link(page, 'Overview')).toHaveAttribute('aria-current', 'page');
    await expect(link(page, 'History')).not.toHaveAttribute('aria-current');
    await page.waitForLoadState('networkidle');
    expect(found).toEqual([]);
});

test('the font and the favicon come from the console itself', async ({ page, console }) => {
    const fonts: string[] = [];
    page.on('response', response => {
        if (response.request().resourceType() === 'font' && response.ok()) {
            fonts.push(response.url());
        }
    });
    await page.goto(console.url);
    await expect.poll(() => page.evaluate(async () => {
        await document.fonts.ready;
        return [...document.fonts].some(
            face => face.family.includes('Host Grotesk') && face.status === 'loaded');
    })).toBe(true);
    expect(fonts.length).toBeGreaterThan(0);
    for (const url of fonts) expect(url).toContain(`${console.url}/assets/`);
    // Favicon requests are not reported to the page, so ask for it here.
    const href = await page.locator('link[rel=icon]').getAttribute('href');
    expect(href).toMatch(/^\/assets\//);
    const icon = await page.request.get(`${console.url}${href}`);
    expect(icon.status()).toBe(200);
    expect(icon.headers()['content-type']).toContain('image/svg+xml');
});

test('the icon of the tab is white where the system is dark', async ({ page, console }) => {
    const fill = async () => {
        const href = await page.locator('link[rel=icon]').getAttribute('href');
        const icon = await page.request.get(`${console.url}${href}`);
        return /<g fill="([^"]+)"/.exec(await icon.text())?.[1];
    };
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto(console.url);
    await expect.poll(fill).toBe('#FFFFFF');
    await page.emulateMedia({ colorScheme: 'light' });
    await expect.poll(fill).toBe('#000000');
});

test('the pages of the header', async ({ page, console }) => {
    const found = complaints(page);
    await page.goto(console.url);
    await link(page, 'Map').click();
    await expect(page).toHaveURL(`${console.url}/map`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Map');
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    await expect(link(page, 'Map')).toHaveAttribute('aria-current', 'page');
    await expect(page).toHaveTitle('Map | PyOrchestrate');
    await link(page, 'Agents').click();
    await expect(page).toHaveURL(`${console.url}/agents`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Agents');
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    await expect(link(page, 'Agents')).toHaveAttribute('aria-current', 'page');
    await expect(page).toHaveTitle('Agents | PyOrchestrate');
    await link(page, 'History').click();
    await expect(page).toHaveURL(`${console.url}/history`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('History');
    await expect(link(page, 'History')).toHaveAttribute('aria-current', 'page');
    await link(page, 'Logs').click();
    await expect(page).toHaveURL(`${console.url}/logs`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Logs');
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    await expect(link(page, 'Logs')).toHaveAttribute('aria-current', 'page');
    await expect(page).toHaveTitle('Logs | PyOrchestrate');
    await link(page, 'Manifest').click();
    await expect(page).toHaveURL(`${console.url}/manifest`);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Manifest');
    await expect(link(page, 'Manifest')).toHaveAttribute('aria-current', 'page');
    await expect(page).toHaveTitle('Manifest | PyOrchestrate');
    await link(page, 'Overview').click();
    await expect(page).toHaveURL(`${console.url}/`);
    await expect(page.getByRole('banner')).toBeVisible();
    await page.waitForLoadState('networkidle');
    expect(found).toEqual([]);
});

test('on a phone the pages of the header are on one line', async ({ page, console }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto(console.url);
    await expect(link(page, 'Manifest')).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const tops = await page.getByRole('navigation', { name: 'Pages' }).getByRole('link')
        .evaluateAll(links => links.map(item => item.getBoundingClientRect().top));
    expect(tops).toHaveLength(6);
    expect(new Set(tops).size).toBe(1);
});

test('on a phone the search opens in place of the first line', async ({ page, console }) => {
    const found = complaints(page);
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto(console.url);
    const header = page.getByRole('banner');
    const field = header.getByRole('combobox', { name: 'Search' });
    const sign = header.getByRole('button', { name: 'Open search' });
    await expect(sign).toBeVisible();
    await expect(field).toBeHidden();
    await page.evaluate(() => document.fonts.ready);
    const height = (await header.boundingBox())!.height;

    await sign.click();
    await expect(field).toBeFocused();
    await expect(sign).toBeHidden();
    expect((await header.boundingBox())!.height).toBe(height);
    await page.keyboard.press('Escape');
    await expect(field).toBeHidden();
    await expect(sign).toBeFocused();

    await sign.click();
    await header.getByRole('button', { name: 'Close search' }).click();
    await expect(field).toBeHidden();
    await expect(sign).toBeFocused();

    // What is chosen closes it too, also when its page is the one already open.
    for (let time = 0; time < 2; time++) {
        await sign.click();
        await field.fill('a');
        await header.getByRole('option').first().click();
        await expect(page).not.toHaveURL(`${console.url}/`);
        await expect(field).toBeHidden();
        await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    }

    // The browser reports an error when the size changes as a page moves to the next.
    await page.waitForFunction(() => !document.activeViewTransition);
    await page.setViewportSize({ width: 1280, height: 800 });
    await expect(field).toBeVisible();
    await expect(sign).toBeHidden();
    await page.waitForLoadState('networkidle');
    expect(found).toEqual([]);
});

test('a reading cut off by leaving for another document is no complaint', async ({ page, console }) => {
    const found = complaints(page);
    await page.goto(console.url);
    await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
    // A reading that starts here and is still unanswered when the document goes.
    await page.route('**/api/workloads', () => {});
    await page.waitForRequest('**/api/workloads');
    await link(page, 'History').click();
    // Every page is in this application now: only an address leaves the document.
    await page.evaluate(() => { location.href = '/manifest'; });
    await page.waitForURL('**/manifest');
    await page.unroute('**/api/workloads');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Manifest');
    await page.waitForLoadState('networkidle');
    expect(found).toEqual([]);
});

test('a reading given up for a page that needs more is no complaint', async ({ page, console }) => {
    const found = complaints(page);
    await page.goto(console.url);
    await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
    // Still unanswered when the Map asks for the connections too.
    await page.route('**/api/workloads', () => {});
    await page.waitForRequest('**/api/workloads');
    const failed = page.waitForEvent('requestfailed');
    await link(page, 'Map').click();
    expect((await failed).url()).toBe(`${console.url}/api/workloads`);
    await page.unroute('**/api/workloads');
    await expect(page.getByRole('region', { name: 'Connections' })).toBeVisible();
    expect(found).toEqual([]);
});

test('a workload is named by the address, slashes included', async ({ page, console }) => {
    await page.goto(`${console.url}/workloads/reports/night%20shift`);
    // There is none of that name, and the page says which was asked for.
    await expect(page.getByRole('heading', { level: 1 }))
        .toHaveText('There is no workload called "reports/night shift"');
    await expect(link(page, 'Overview')).toHaveAttribute('aria-current', 'page');
});

test('the theme follows the system', async ({ page, console }) => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(console.url);
    const body = page.locator('body');
    await expect(body).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    await page.emulateMedia({ colorScheme: 'dark' });
    await expect(body).toHaveCSS('background-color', 'rgb(0, 0, 0)');
    const mark = page.getByRole('link', { name: 'PyOrchestrate, overview' });
    await expect(mark).toHaveCSS('color', 'rgb(255, 255, 255)');
});

test('a theme can be chosen, and stays', async ({ page, console, context }) => {
    const found = complaints(page);
    const theme = (on: Page) => on.getByRole('banner').getByRole('combobox', { name: 'Theme' });
    const white = 'rgb(255, 255, 255)';
    const black = 'rgb(0, 0, 0)';
    const ground = (on: Page) => expect(on.locator('body'));
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(console.url);
    await expect(theme(page)).toHaveValue('system');
    const other = await context.newPage();
    await other.emulateMedia({ colorScheme: 'light' });
    await other.goto(`${console.url}/history`);
    await theme(page).selectOption('Dark');
    await ground(page).toHaveCSS('background-color', black);
    // The other tabs follow, and so do the other pages.
    await ground(other).toHaveCSS('background-color', black);
    await expect(theme(other)).toHaveValue('dark');
    await other.close();
    await link(page, 'Logs').click();
    await ground(page).toHaveCSS('background-color', black);
    await page.reload();
    await expect(theme(page)).toHaveValue('dark');
    await ground(page).toHaveCSS('background-color', black);
    // Nothing is drawn before the script that sets it, or it would flash.
    await expect(page.locator('script[type=module]')).toHaveAttribute('blocking', 'render');
    await page.emulateMedia({ colorScheme: 'dark' });
    await theme(page).selectOption('Light');
    await ground(page).toHaveCSS('background-color', white);
    await theme(page).selectOption('System');
    await ground(page).toHaveCSS('background-color', black);
    await page.emulateMedia({ colorScheme: 'light' });
    await ground(page).toHaveCSS('background-color', white);
    expect(found).toEqual([]);
});

test('the theme lasts as long as the page where nothing can be kept', async ({ page, console }) => {
    const found = complaints(page);
    await page.addInitScript(() => Object.defineProperty(window, 'localStorage', {
        get() { throw new DOMException('denied', 'SecurityError'); },
    }));
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(console.url);
    await page.getByRole('combobox', { name: 'Theme' }).selectOption('Dark');
    await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(0, 0, 0)');
    await link(page, 'Agents').click();
    await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(0, 0, 0)');
    expect(found).toEqual([]);
});

test.describe('on a phone that is touched', () => {
    test.use({
        hasTouch: true, isMobile: true, viewport: { width: 440, height: 880 },
        options: { server: ['--enable-auth', '--auth-token', 'sesame'] },
    });

    /** The sizes of text of what can be typed into: under 16px, Safari zooms in. */
    const sizes = (page: Page) => page.locator('input:not([type=checkbox]), select, textarea')
        .evaluateAll(fields => [...new Set(
            fields.map(field => getComputedStyle(field).fontSize))]);

    test('no field has text that Safari would zoom into', async ({ page, console }) => {
        await page.goto(`${console.url}/history`);
        const token = page.getByLabel('Token');
        await expect(token).toHaveCSS('font-size', '16px');
        await token.fill('sesame');
        await page.getByRole('button', { name: 'Open', exact: true }).click();
        await page.getByRole('button', { name: 'Open search' }).click();
        await expect(page.getByRole('combobox', { name: 'Search' }))
            .toHaveCSS('font-size', '16px');
        await expect(page.getByRole('textbox', { name: 'Workload' }))
            .toHaveCSS('font-size', '16px');
        await link(page, 'Manifest').click();
        await page.getByRole('button', { name: 'YAML', exact: true }).click();
        await expect(page.getByLabel('Manifest as YAML')).toBeVisible();
        // The form is there too, hidden: its fields have the same rule.
        expect(await sizes(page)).toEqual(['16px']);
    });
});

test('the focus is on the heading of a page opened before the first reading', async ({
    page, console,
}) => {
    let release = () => {};
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/workloads', async route => {
        await held;
        await route.continue();
    });
    await page.goto(console.url);
    await link(page, 'Map').click();
    await expect(page.getByRole('heading', { name: 'Connecting to the orchestrator' }))
        .toBeFocused();
    release();
    await expect(page.getByRole('heading', { level: 1, name: 'Map' })).toBeFocused();
});
