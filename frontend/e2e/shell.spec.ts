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
        .toHaveText(['Overview', 'Agents', 'History', 'Logs', 'Manifest']);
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

test('the pages of the header', async ({ page, console }) => {
    const found = complaints(page);
    await page.goto(console.url);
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
    expect(tops).toHaveLength(5);
    expect(new Set(tops).size).toBe(1);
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
        await page.getByRole('button', { name: 'Open' }).click();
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
