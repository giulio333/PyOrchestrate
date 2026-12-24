// At the edges of the form no edit is lost or lands in the wrong place: answers that
// come late, are a refusal or never come, and hands that are quicker than them.
import type { Locator, Page } from '@playwright/test';
import {
    EXAMPLE, WORDS, cannotPreview, change, changed, discard, discardButton, elsewhere, expect, expectYaml,
    field, holdDrafts, open, press, preview, previewButton, replicas, scale, set, shown, stays,
    test, typeOver,
} from './manifest-page';

const DRAFT = '**/api/manifest/draft';
const deploymentOf = (page: Page, service: string) => field(page, `${service} workload`);
const pathOf = (page: Page, address: string) => field(page, `Route ${address} path`);

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: EXAMPLE } });

const refuse = (page: Page, detail: string) =>
    page.route(DRAFT, route => route.fulfill({ status: 400, json: { detail } }));
const lose = (page: Page) => page.route(DRAFT, route => route.abort());

/** It holds what was chosen or typed, marked, says why, and stops the preview. */
async function expectKept(page: Page, control: Locator, value: string, why: string) {
    await expect(control).toHaveAttribute('aria-invalid', 'true');
    await expect(control).toHaveValue(value);
    await expect(control).toHaveAccessibleDescription(new RegExp(why));
    await cannotPreview(page);
}

test.describe('an answer that comes late', () => {
    test('leaves the focus where the person has gone', async ({ page, console }) => {
        await open(page, console);
        for (const ask of [
            () => press(page, 'Use a value for system-disk min_free_percent'),
            async () => {
                await press(page, 'Take system-disk min_free_percent from a ConfigMap');
                await field(page, 'ConfigMap for system-disk min_free_percent')
                    .selectOption({ label: 'disk-defaults.min_free_percent' });
            },
        ]) {
            const release = await holdDrafts(page);
            await ask();
            await typeOver(page, 'system-disk replicas', '1');
            const answered = page.waitForResponse(DRAFT);
            release();
            await (await answered).finished();
            await page.waitForTimeout(200);
            await page.keyboard.insertText('2');
            await expect(replicas(page)).toHaveValue('12');
            await expect(replicas(page)).toBeFocused();
            await replicas(page).fill('1');
            await page.unroute(DRAFT);
        }
    });

    test('finds a choice as it was made', async ({ page, console }) => {
        await open(page, console);
        const release = await holdDrafts(page);
        await deploymentOf(page, 'system-disk').selectOption('temp-disk');
        await stays(page, async () =>
            await deploymentOf(page, 'system-disk').inputValue() === 'temp-disk');
        release();
        await expectYaml(page, /system-disk:\n +workload: temp-disk\n/);
        await expect(deploymentOf(page, 'system-disk')).toHaveValue('temp-disk');
        await discard(page);
        await expect(deploymentOf(page, 'system-disk')).toHaveValue('system-disk');
    });

    test('does not have a choice bring back what was removed', async ({ page, console }) => {
        await open(page, console);
        const release = await holdDrafts(page);
        await press(page, 'Remove Service system-disk');
        await deploymentOf(page, 'system-disk').selectOption('temp-disk');
        release();
        await expect(shown(page, /the field is no longer there/).first()).toBeVisible();
        await expect(deploymentOf(page, 'system-disk')).toHaveCount(0);
        await expectYaml(page, /services:\n +temp-disk:\n/);
    });

    test('does not have a new value bring back its ConfigMap', async ({ page, console }) => {
        await open(page, console);
        await field(page, 'New key of disk-defaults').fill('note');
        await field(page, 'New value of disk-defaults').fill('a');
        const release = await holdDrafts(page);
        await press(page, 'Remove ConfigMap disk-defaults');
        await press(page, 'Add value to disk-defaults');
        release();
        await expect(shown(page, /ConfigMap disk-defaults is no longer there/).first())
            .toBeVisible();
        await expectYaml(page, /note: a/, false);
    });

    test('gives a Deployment the value its ConfigMap has by then', async ({ page, console }) => {
        await open(page, console);
        const release = await holdDrafts(page);
        await set(page, 'disk-defaults min_free_percent', '12');
        await press(page, 'Use a value for system-disk min_free_percent');
        release();
        await expect(field(page, 'system-disk min_free_percent')).toBeEditable();
        await expect(field(page, 'system-disk min_free_percent')).toHaveValue('12.0');
    });
});

test.describe('a choice that is not taken', () => {
    test('stays, says why and stops the preview until it is put back', async ({
        page, console,
    }) => {
        await open(page, console);
        await set(page, 'system-disk replicas', '2');
        await expect(discardButton(page)).toBeVisible();
        await refuse(page, 'not this one');
        const deployment = deploymentOf(page, 'system-disk');
        await deployment.selectOption('temp-disk');
        await expectKept(page, deployment, 'temp-disk', 'not this one');
        await expect(shown(page, 'system-disk workload: not this one')).toBeVisible();
        // Another edit does not make it forgotten.
        await page.unroute(DRAFT);
        await replicas(page).focus();
        await refuse(page, 'not this one');
        await expectKept(page, deployment, 'temp-disk', 'not this one');
        await page.unroute(DRAFT);
        await deployment.selectOption('system-disk');
        await expect(deployment).not.toHaveAttribute('aria-invalid');
        await expect(previewButton(page)).toBeEnabled();
        await expectYaml(page, /system-disk:\n +workload: system-disk\n/);
    });

    test('is sent again by leaving it, once something answers', async ({ page, console }) => {
        await open(page, console);
        await lose(page);
        const service = field(page, 'Route /disk/system service');
        await service.focus();
        await service.selectOption('temp-disk');
        await expectKept(page, service, 'temp-disk', 'does not answer');
        await page.unroute(DRAFT);
        await service.focus();
        await service.blur();
        await expect(service).not.toHaveAttribute('aria-invalid');
        await expectYaml(page, /path: \/disk\/system\n +service: temp-disk\n/);
        await preview(page);
    });

    test('is still there after a visit to another page', async ({ page, console }) => {
        await open(page, console);
        await press(page, 'Use a value for system-disk min_free_percent');
        const value = field(page, 'system-disk min_free_percent');
        await expect(value).toBeEditable();
        await press(page, 'Take system-disk min_free_percent from a ConfigMap');
        await lose(page);
        const source = field(page, 'ConfigMap for system-disk min_free_percent');
        await source.selectOption({ label: 'disk-defaults.min_free_percent' });
        await expect(source).toHaveAttribute('aria-invalid', 'true');
        await page.getByRole('link', { name: 'History', exact: true }).click();
        await expect(page.getByRole('heading', { level: 1, name: 'History' })).toBeVisible();
        await page.getByRole('link', { name: 'Manifest', exact: true }).click();
        await expect(source).toHaveAttribute('aria-invalid', 'true');
        await expect(source.locator('option:checked')).toHaveText('disk-defaults.min_free_percent');
        await cannotPreview(page);
        await press(page, 'Write system-disk min_free_percent here');
        await expect(value).toHaveValue('10.0');
        await expect(previewButton(page)).toBeEnabled();
    });

    test('is what a box is too', async ({ page, console }) => {
        await open(page, console);
        const box = page.getByRole('checkbox', { name: 'status' }).first();
        await lose(page);
        await box.click();
        await expect(box).toHaveAttribute('aria-invalid', 'true');
        await expect(box).not.toBeChecked();
        await expect(box).toHaveAccessibleDescription(/does not answer/);
        await cannotPreview(page);
        await page.unroute(DRAFT);
        await box.click();
        await expect(box).toBeChecked();
        await expect(box).not.toHaveAttribute('aria-invalid');
        await expect(previewButton(page)).toBeEnabled();
        await expect(discardButton(page)).toBeHidden();
    });
});

test.describe('the path of a Route', () => {
    test('already taken is refused where it is typed', async ({ page, console }) => {
        await open(page, console);
        const second = pathOf(page, '/disk/temp');
        await set(page, 'Route /disk/temp path', '/disk/system');
        await expectKept(page, second, '/disk/system', '^/disk/system already exists$');
        // Each is still itself: the edit and the removal of one leave the other alone.
        await field(page, 'Route /disk/temp service').selectOption('system-disk');
        await expectYaml(page, /\/disk\/system\n +service: system-disk\n/);
        await expectYaml(page, /\/disk\/temp\n +service: system-disk\n/);
        await press(page, 'Remove Route /disk/temp');
        await expectYaml(page, /path: \/disk\/temp/, false);
        await expectYaml(page, /path: \/disk\/system\n/);
        await expect(previewButton(page)).toBeEnabled();
    });

    test('edited twice in a row is the second', async ({ page, console }) => {
        await open(page, console);
        const release = await holdDrafts(page);
        await pathOf(page, '/disk/system').fill('/one');
        await page.keyboard.press('Enter');
        await page.keyboard.insertText('-two');
        await page.keyboard.press('Enter');
        await field(page, 'Route /disk/system service').selectOption('temp-disk');
        release();
        await expectYaml(page, /path: \/one-two\n +service: temp-disk\n/);
        await expect(pathOf(page, '/one-two')).toHaveValue('/one-two');
        await expect(page.getByRole('main')).not.toContainText('no longer there');
    });

    test('answered while it is typed further leaves nothing behind', async ({ page, console }) => {
        await open(page, console);
        const release = await holdDrafts(page);
        await pathOf(page, '/disk/system').fill('/one');
        await page.keyboard.press('Enter');
        await page.keyboard.insertText('-two');
        release();
        const path = pathOf(page, '/one');
        await expect(path).toBeFocused();
        await expect(path).toHaveValue('/one-two');
        await path.fill('/one');
        await path.blur();
        await discard(page);
        // Nothing is being edited any more: the page follows, and tells no news.
        await scale(console, 2);
        await expect(replicas(page)).toHaveValue('2');
        await expect(elsewhere(page)).toHaveCount(0);
    });

    test('that got no answer stays, and goes with the next one', async ({ page, console }) => {
        await open(page, console);
        await lose(page);
        await set(page, 'Route /disk/system path', '/one');
        const path = pathOf(page, '/disk/system');
        await expectKept(page, path, '/one', 'does not answer');
        await page.unroute(DRAFT);
        await path.press('Enter');
        await expect(pathOf(page, '/one')).toHaveValue('/one');
        await expect(pathOf(page, '/one')).not.toHaveAttribute('aria-invalid');
        await preview(page);
        await expect(change(page, '/one')).toContainText(WORDS.added);
        await expect(change(page, '/disk/system')).toContainText(WORDS.removed);
    });

    test('is its own also where two were given the same by hand', async ({ page, console }) => {
        await open(page, console);
        await press(page, 'YAML');
        const text = page.getByRole('textbox', { name: 'Manifest as YAML' });
        await expect(text).toHaveValue(/path: \/disk\/temp/);
        await text.fill(changed(await text.inputValue(), 'path: /disk/temp', 'path: /disk/system'));
        await press(page, 'Form');
        await expect(pathOf(page, '/disk/system')).toHaveCount(2);
        await expect(replicas(page)).toBeEnabled();
        await pathOf(page, '/disk/system').last().fill('/other');
        await pathOf(page, '/disk/system').last().blur();
        await expectYaml(page, /\/disk\/system\n +service: system-disk\n/);
        await expectYaml(page, /\/other\n +service: temp-disk\n/);
    });
});
