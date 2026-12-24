// What the page says, and to whom: under the text it is about, to a screen reader, on
// the other pages while they stand still.
import type { Page } from '@playwright/test';
import {
    CODE, EXAMPLE, change, changed, discard, discardButton, download, expect, expectYaml, field,
    open, press, preview, previewButton, replicas, scale, set, test, yaml,
} from './manifest-page';

const DRAFT = '**/api/manifest/draft';
const alert = (page: Page) => page.getByRole('alert');
const title = (page: Page) => page.getByRole('heading', { name: 'Changes', exact: true });
const pageLink = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name });

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: EXAMPLE } });

/** Two lines for one name, and what is said of it by the text itself. */
async function writeTwice(page: Page) {
    await press(page, 'YAML');
    await expect(yaml(page)).toHaveValue(/version: 1/);
    const text = await yaml(page).inputValue();
    await yaml(page).fill(changed(text, 'version: 1', 'version: 1\nversion: 1'));
    await expect(yaml(page)).toHaveAttribute('aria-invalid', 'true');
    await expect(yaml(page)).toHaveAccessibleDescription(/^line 2, column 1/);
    const under = page.getByRole('main').locator(`#${await yaml(page)
        .evaluate(box => CSS.escape(box.getAttribute('aria-describedby')!))}`);
    await expect(under).toBeVisible();
    expect((await under.boundingBox())!.y).toBeGreaterThan((await yaml(page).boundingBox())!.y);
    await yaml(page).fill(text);
    await expect(yaml(page)).not.toHaveAttribute('aria-describedby');
}

async function failToRemove(page: Page) {
    await page.route(DRAFT, route => route.abort());
    await press(page, 'Remove Route /disk/temp');
    await expect(alert(page)).toHaveText(/The web server does not answer/);
    await expect(alert(page)).toBeInViewport();
    await page.unroute(DRAFT);
    await press(page, 'Remove Route /disk/temp');
    await expect(alert(page)).toHaveCount(0);
    await expectYaml(page, /\/disk\/temp/, false);
}

test('a text that is wrong has the reason under it', async ({ page, console }) => {
    await open(page, console);
    await writeTwice(page);
});

test('a removal that is not made interrupts to say why', async ({ page, console }) => {
    await open(page, console);
    await failToRemove(page);
});

test.describe('read only', () => {
    test.use({ options: { server: [], program: EXAMPLE } });

    test('the reasons are said all the same', async ({ page, console }) => {
        await open(page, console);
        await writeTwice(page);
        await press(page, 'Form');
        await failToRemove(page);
    });
});

test('a draft that goes, or comes back, leaves the focus by the changes', async ({
    page, console,
}) => {
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await discardButton(page).press('Enter');
    await expect(discardButton(page)).toBeHidden();
    await expect(title(page)).toBeFocused();
    await set(page, 'system-disk replicas', '2');
    await preview(page);
    await page.getByRole('button', { name: 'Apply 1 change', exact: true }).click();
    const back = page.getByRole('button', { name: 'Load previous version', exact: true });
    await back.press('Enter');
    await expect(back).toBeHidden();
    await expect(discardButton(page)).toBeVisible();
    await expect(title(page)).toBeFocused();
});

test('a change made elsewhere interrupts whoever is editing', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await expect(discardButton(page)).toBeVisible();
    await scale(console, 3);
    await expect(alert(page)).toContainText('The orchestrator changed while you were editing');
    await expect(alert(page)).toContainText('from 1 to 3');
});

test('the boxes of each Route are a group of their own', async ({ page, console }) => {
    await open(page, console);
    for (const address of ['/disk/system', '/disk/temp']) {
        const group = page.getByRole('group', { name: `Capabilities of ${address}`, exact: true });
        await expect(group.getByRole('checkbox', { name: 'status' })).toBeVisible();
    }
});

test('the other pages say why they stand still', async ({ page, console }) => {
    const banner = page.getByRole('banner');
    const address = console.engine.address.replace('tcp://', '');
    await open(page, console);
    await expect(banner).toContainText(address);
    await set(page, 'system-disk replicas', '2');
    await expect(discardButton(page)).toBeVisible();
    for (const [what, name, word] of [
        ['preview', 'Preview changes', 'Previewing'], ['apply', 'Apply 1 change', 'Applying'],
    ] as const) {
        let release = () => {};
        const gate = new Promise<void>(resolve => { release = resolve; });
        await page.route(`**/api/manifest/${what}`, async route => {
            await gate;
            await route.continue();
        });
        await press(page, name);
        await expect(banner).toContainText(word);
        await pageLink(page, 'History').click();
        await expect(page.getByRole('heading', { level: 1, name: 'History' })).toBeVisible();
        await expect(banner).toContainText(word);
        await expect(banner).not.toContainText(address);
        release();
        await expect(banner).toContainText(address);
        await expect(banner).not.toContainText(word);
        await pageLink(page, 'Manifest').click();
    }
    await expect(replicas(page)).toHaveValue('2');
});

test('the form shows what was answered while the YAML was looked at', async ({
    page, console,
}) => {
    await open(page, console);
    let release = () => {};
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route(DRAFT, async route => {
        await gate;
        await route.continue();
    });
    await set(page, 'Worker slots', '4');
    await field(page, 'Route /disk/temp service').selectOption('system-disk');
    await press(page, 'YAML');
    release();
    await expect(yaml(page)).toHaveValue(/maxWorkers: 4/);
    await expect(yaml(page)).toHaveValue(/disk\/temp\n +service: system-disk/);
    await page.unroute(DRAFT);
    await yaml(page).fill(changed(await yaml(page).inputValue(), 'replicas: 1', 'replicas: 2'));
    await expect(previewButton(page)).toBeEnabled();
    await press(page, 'Form');
    await expect(replicas(page)).toHaveValue('2');
    await expect(field(page, 'Worker slots')).toHaveValue('4');
    await expect(field(page, 'Route /disk/temp service')).toHaveValue('system-disk');
    await expect(replicas(page)).toBeEnabled();
    await preview(page);
    await expect(change(page, 'system-disk').first()).toContainText('from 1 to 2');
    await discard(page);
});

test.describe('with values set in code', () => {
    test.use({ options: { server: ['--allow-control'], program: CODE } });

    test('the file to keep names only what it lacks', async ({ page, console }) => {
        await open(page, console, 'reporter replicas');
        expect(await download(page)).toContain('"deployments.reporter.config.interval"');
        await press(page, 'Use a value for reporter interval');
        await set(page, 'reporter interval', '7');
        await expect(discardButton(page)).toBeVisible();
        const text = await download(page);
        expect(text).toMatch(/interval: 7\.0/);
        expect(text).not.toContain('config.interval"');
        expect(text).toContain('"deployments.reporter.config.output_dir"');
    });
});
