// The index of a long form: where one is in it, what the draft does to it, and how to
// get to any part of it.
import type { Locator, Page } from '@playwright/test';
import {
    applyButton, applyElsewhere, changes, discard, discardButton, expect, expectYaml, field,
    LONG, open, press, preview, previewButton, set, test, typeOver, yaml,
} from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({
    options: { server: ['--allow-control'], program: LONG },
    viewport: { width: 1280, height: 900 },
});

const SECTIONS = ['Deployments', 'ConfigMaps', 'Services', 'Routes', 'Orchestrator'];

const index = (page: Page) => page.getByRole('navigation', { name: 'On this page' });
/** By its name, whatever is said beside it. */
const entry = (page: Page, name: string) =>
    index(page).getByRole('button', { name: new RegExp(`^${name}( |$)`) });
const current = (page: Page) => index(page).locator('[aria-current]');
const section = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
const title = (page: Page, name: string, of = 'Deployments') =>
    section(page, of).getByRole('heading', { name, exact: true });
const menu = (page: Page) => page.getByRole('combobox', { name: 'Go to' });

const top = async (of: Locator) => (await of.boundingBox())!.y;

/** Its title is where a jump leaves it, also after the page has stopped. */
async function expectOnTop(of: Locator, below = 0) {
    await expect.poll(async () => Math.abs(await top(of) - below - 24), 'on top').toBeLessThan(16);
}

test('an entry leads to its resource, and is the current one', async ({ page, console }) => {
    await open(page, console);
    await expect(current(page).first()).toHaveText(/^Deployments/);
    for (const name of ['disk-09', 'temp-disk']) {
        await entry(page, name).click();
        await expectOnTop(title(page, name));
        await expect(title(page, name)).toBeFocused();
        await expect(entry(page, name)).toHaveAttribute('aria-current', 'location');
    }
});

test('the last section is current too, though it cannot get on top', async ({ page, console }) => {
    await open(page, console);
    await entry(page, 'Orchestrator').click();
    await expect(field(page, 'Worker slots')).toBeInViewport();
    await expect(entry(page, 'Orchestrator')).toHaveAttribute('aria-current', 'location');
    await entry(page, 'Deployments').click();
    await expect(entry(page, 'Deployments')).toHaveAttribute('aria-current', 'location');
    // Without a click: down to the end.
    await page.mouse.move(400, 400);
    await page.mouse.wheel(0, 100_000);
    await expect(entry(page, 'Orchestrator')).toHaveAttribute('aria-current', 'location');
});

test('it follows what is read, with every section in sight', async ({ page, console }) => {
    await open(page, console);
    await page.mouse.move(400, 400);
    for (let turn = 0; turn < 5; turn++) {
        await page.mouse.wheel(0, 700);
        await page.waitForTimeout(150);
        for (const name of SECTIONS) await expect(entry(page, name)).toBeInViewport();
        await expect(current(page).last()).toBeInViewport({ ratio: 0.9 });
    }
    await expect(current(page).last()).toHaveText(/^disk-/);
});

test('only the section that is read shows its names', async ({ page, console }) => {
    await open(page, console);
    await expect(entry(page, 'disk-01')).toBeVisible();
    await expect(index(page).getByRole('button', { name: 'disk-defaults' })).toHaveCount(0);
    await entry(page, 'ConfigMaps').click();
    await expect(entry(page, 'disk-defaults')).toBeVisible();
    await expect(entry(page, 'disk-01')).toHaveCount(0);
});

test('it says what is edited, added and refused', async ({ page, console }) => {
    await open(page, console);
    await expect(entry(page, 'Deployments')).toHaveText(/14$/);
    await set(page, 'disk-05 replicas', '1');
    await expect(entry(page, 'disk-05')).toHaveText(/Edited$/);
    await expect(entry(page, 'Deployments')).toHaveText(/1 edited$/);
    await field(page, 'New Deployment name').fill('more');
    await press(page, 'Add Deployment');
    await expect(entry(page, 'more')).toHaveText(/Added$/);
    await expect(entry(page, 'Deployments')).toHaveText(/2 edited$/);
    await set(page, 'disk-05 execution_interval', '[1');
    await expect(entry(page, 'disk-05')).toHaveText(/Refused$/);
    await expect(entry(page, 'Deployments')).toHaveText(/Refused$/);
    await discard(page);
    await expect(entry(page, 'Deployments')).toHaveText(/14$/);
    await expect(entry(page, 'disk-05')).toHaveText('disk-05');
});

test('what was being typed is sent, and the jump lands', async ({ page, console }) => {
    await open(page, console);
    await typeOver(page, 'system-disk replicas', '2');
    await entry(page, 'disk-04').click();
    await expect(discardButton(page)).toBeVisible();
    await expectOnTop(title(page, 'disk-04'));
    await expectYaml(page, /system-disk:\n +agent: DiskMonitor\n +replicas: 2/);
});

test('a refusal above does not move what was gone to', async ({ page, console }) => {
    await open(page, console);
    await typeOver(page, 'system-disk execution_interval', '[1');
    await entry(page, 'disk-02').click();
    await expect(entry(page, 'system-disk')).toHaveText(/Refused$/);
    await expectOnTop(title(page, 'disk-02'));
    await expect(entry(page, 'disk-02')).toHaveAttribute('aria-current', 'location');
});

test('what was gone to may be removed, here or elsewhere', async ({ page, console }) => {
    await open(page, console);
    await entry(page, 'disk-12').click();
    await expect(entry(page, 'disk-12')).toHaveAttribute('aria-current', 'location');
    await press(page, 'Remove Deployment disk-12');
    await expect(entry(page, 'disk-12')).toHaveCount(0);
    await expect(current(page).last()).toBeVisible();
    await discard(page);
    await entry(page, 'disk-11').click();
    await applyElsewhere(console, [{ op: 'remove', path: ['deployments', 'disk-11'] }]);
    await expect(entry(page, 'disk-11')).toHaveCount(0);
    await expect(current(page).last()).toBeVisible();
});

test('it works while the form does not, and is not beside the YAML', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'YAML');
    await expect(yaml(page)).toBeVisible();
    await expect(index(page)).toHaveCount(0);
    await yaml(page).fill('version: [');
    await press(page, 'Form');
    await expect(field(page, 'system-disk replicas')).toBeDisabled();
    await entry(page, 'disk-08').click();
    await expectOnTop(title(page, 'disk-08'));
});

test('the names of a preview lead to what changes', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'disk-12 replicas', '1');
    await set(page, 'Worker slots', '5');
    await page.getByRole('button', { name: 'Remove Route /disk/temp' }).click();
    await preview(page);
    await expect(changes(page)).toHaveCount(3);
    // The changes are what is read there now, with their button in reach.
    await expect(index(page)).toHaveCount(0);
    await expect(applyButton(page)).toBeInViewport();
    const name = (of: string) => changes(page).getByRole('button', { name: of, exact: true });
    await name('disk-12').click();
    await expectOnTop(title(page, 'disk-12'));
    await expect(title(page, 'disk-12')).toBeFocused();
    await name('Worker slots').click();
    await expect(field(page, 'Worker slots')).toBeInViewport();
    await expect(name('Route /disk/temp')).toHaveCount(0);
    await press(page, 'YAML');
    await expect(changes(page)).toHaveCount(3);
    await expect(changes(page).getByRole('button')).toHaveCount(0);
    await press(page, 'Form');
    await expect(name('disk-12')).toBeVisible();
    await discard(page);
    await expect(index(page)).toBeVisible();
});

test('a preview without changes leaves the index', async ({ page, console }) => {
    await open(page, console);
    await previewButton(page).click();
    await expect(changes(page)).toHaveText(['No changes']);
    await expect(index(page)).toBeVisible();
});

test('with the keys', async ({ page, console }) => {
    await open(page, console);
    await previewButton(page).focus();
    await page.keyboard.press('Tab');
    await expect(entry(page, 'Deployments')).toBeFocused();
    for (let times = 0; times < 3; times++) await page.keyboard.press('Tab');
    await expect(entry(page, 'disk-01')).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(title(page, 'disk-01')).toBeFocused();
    await expectOnTop(title(page, 'disk-01'));
    expect(await title(page, 'disk-01').evaluate(h3 => h3.matches(':focus-visible'))).toBe(true);
    // On from there, into the form.
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Remove Deployment disk-01' })).toBeFocused();
});

test.describe('on a short window', () => {
    test.use({ viewport: { width: 1280, height: 700 } });

    test('only the sections, and the button under them in reach', async ({ page, console }) => {
        await open(page, console);
        for (const name of SECTIONS) await expect(entry(page, name)).toBeVisible();
        await expect(entry(page, 'disk-01')).toHaveCount(0);
        await entry(page, 'Routes').click();
        await expectOnTop(title(page, 'Routes', 'Routes'));
        await expect(page.getByRole('button', { name: 'Download YAML' })).toBeInViewport();
    });
});

test.describe('on a window with nothing to scroll', () => {
    test.use({ viewport: { width: 1280, height: 9000 } });

    test('the first section is the current one', async ({ page, console }) => {
        await open(page, console);
        await expect(current(page).first()).toHaveText(/^Deployments/);
        await entry(page, 'Routes').click();
        await expect(entry(page, 'Routes')).toHaveAttribute('aria-current', 'location');
    });
});

test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 844 } });

    test('one line says where one is, and opens a menu', async ({ page, console }) => {
        await open(page, console);
        await expect(index(page)).toBeHidden();
        await expect(menu(page).locator('option:checked')).toHaveText('Deployments');
        await menu(page).selectOption('disk-07');
        // Below the line, which stays.
        const line = async () => (await menu(page).boundingBox())!;
        await expect.poll(async () => (await line()).y).toBe(0);
        await expect(title(page, 'disk-07')).toBeFocused();
        await expect.poll(async () => await top(title(page, 'disk-07')))
            .toBeGreaterThanOrEqual((await line()).height);
        await expect.poll(async () => await top(title(page, 'disk-07'))).toBeLessThan(90);
        await expect(menu(page).locator('option:checked')).toHaveText('disk-07');

        await menu(page).selectOption('/disk/temp');
        await expect(title(page, '/disk/temp', 'Routes')).toBeInViewport();
        await expect(title(page, '/disk/temp', 'Routes')).toBeFocused();

        await set(page, 'disk-07 replicas', '1');
        await expect(menu(page).locator('option', { hasText: 'disk-07' }))
            .toHaveText('disk-07 (edited)');
        await expect(menu(page)).toBeVisible();
        await preview(page);
        await expect(changes(page)).toHaveCount(1);
        await expect(menu(page)).toBeVisible();
        await expect(applyButton(page)).toBeVisible();
    });
});
