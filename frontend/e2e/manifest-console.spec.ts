// What the page does as a part of the console: with the token, with the other pages,
// on a phone, and with one button that first asks and then does.
import type { Page } from '@playwright/test';
import {
    CODE, EXAMPLE, WORDS, applyButton, cannotApply, change, changes, discardButton, expect,
    expectYaml, field, holdDrafts, holdReadings, open, press, pressThroughAnEdit, preview,
    previewButton, replicas, running, scale, set, shown, test, typeOver, unfold, yaml, openAdder,
} from './manifest-page';

const CONTROL = ['--allow-control'];
const withToken = (token: string) => [...CONTROL, '--enable-auth', '--auth-token', token];
const pageLink = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name });

async function enter(page: Page, token: string) {
    await page.getByLabel('Token').fill(token);
    await press(page, 'Open');
}

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: CONTROL, program: EXAMPLE } });

test('a selected value is replaced by what is typed, also after an answer', async ({
    page, console,
}) => {
    await open(page, console);
    const release = await holdDrafts(page);
    await set(page, 'disk-defaults min_free_percent', '12');
    await replicas(page).selectText();
    const answered = page.waitForResponse('**/api/manifest/draft');
    release();
    await (await answered).finished();
    await expect(discardButton(page)).toBeVisible();
    await page.keyboard.insertText('2');
    await expect(replicas(page)).toHaveValue('2');
    // And when the selected value itself changes under the focus.
    await press(page, 'Discard draft');
    await replicas(page).selectText();
    await scale(console, 3);
    await expect(replicas(page)).toHaveValue('3');
    await page.keyboard.insertText('2');
    await expect(replicas(page)).toHaveValue('2');
});

test('asking twice in a row does not apply what nobody has read', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await previewButton(page).dblclick();
    await expect(applyButton(page)).toBeEnabled();
    expect((await running(console)).generation).toBe(1);
    // Nor do two presses, the second as soon as the button has changed its words.
    await set(page, 'system-disk execution_interval', '7');
    await previewButton(page).press('Enter');
    await expect(applyButton(page)).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(applyButton(page)).toBeEnabled();
    expect((await running(console)).generation).toBe(1);
    // Nor does a key held down.
    await set(page, 'Worker slots', '4');
    await previewButton(page).focus();
    await page.keyboard.down('Enter');
    await expect(change(page, 'Worker slots')).toContainText('from 3 to 4');
    await expect(applyButton(page)).toBeEnabled();
    await expect(applyButton(page)).toBeFocused();
    for (let i = 0; i < 5; i++) await page.keyboard.down('Enter');
    await page.keyboard.up('Enter');
    await expect(shown(page, /^Applied\b/)).toHaveCount(0);
    expect((await running(console)).generation).toBe(1);
    // Pressed on purpose, it does.
    await page.keyboard.press('Enter');
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    await expect(replicas(page)).toBeEnabled();
    expect((await running(console)).generation).toBe(2);
});

test('what is removed leaves the focus in its section', async ({ page, console }) => {
    await open(page, console);
    const title = (name: string) => page.getByRole('heading', { level: 2, name, exact: true });
    const remove = (name: string) =>
        page.getByRole('button', { name: `Remove ${name}`, exact: true });
    await remove('Route /disk/temp').press('Enter');
    await expect(remove('Route /disk/temp')).toHaveCount(0);
    await expect(title('Routes')).toBeFocused();
    await remove('min_free_percent from disk-defaults').press('Enter');
    await expect(field(page, 'disk-defaults min_free_percent')).toHaveCount(0);
    await expect(title('ConfigMaps')).toBeFocused();
    // The Deployments still take it from there: the server says so.
    await previewButton(page).click();
    await expect(page.getByRole('alert')).toContainText('min_free_percent');
    await expect(discardButton(page)).toBeVisible();
});

test('a draft outlives a visit to another page', async ({ page, console }) => {
    const overview = page.getByRole('heading', { level: 1, name: 'Overview' });
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await openAdder(page, 'Add ConfigMap');
    await field(page, 'New ConfigMap name').fill('colors');
    await preview(page);
    await pageLink(page, 'Overview').click();
    await expect(overview).toBeVisible();
    // Until what was read of the manifest is no longer of now.
    for (let i = 0; i < 2; i++) await page.waitForResponse('**/api/history*');
    await page.waitForTimeout(200);
    const held = holdReadings(page);
    await pageLink(page, 'Manifest').click();
    const release = await held;
    await expect(replicas(page)).toHaveValue('2');
    await expect(field(page, 'New ConfigMap name')).toHaveValue('colors');
    // The preview is still there, but nobody knows yet whether it still holds.
    await expect(applyButton(page)).toBeVisible();
    await cannotApply(page);
    release();
    await expect(applyButton(page)).toBeEnabled();
    // Started again at the same generation: the preview was of another one.
    await pageLink(page, 'Overview').click();
    await expect(overview).toBeVisible();
    await console.startEngine();
    await pageLink(page, 'Manifest').click();
    await expect(shown(page, /The orchestrator was started again/).first()).toBeVisible();
    await expect(replicas(page)).toHaveValue('2');
    await expect(previewButton(page)).toBeEnabled();
    await expect(applyButton(page)).toHaveCount(0);
});

test.describe('with a token', () => {
    test.use({ options: { server: withToken('sesame'), program: EXAMPLE } });

    test('a draft outlives a token that is revoked, with what was being typed', async ({
        page, console,
    }) => {
        await page.goto(`${console.url}/manifest`);
        await enter(page, 'sesame');
        await unfold(page);
        await set(page, 'system-disk replicas', '2');
        await expect(discardButton(page)).toBeVisible();
        await typeOver(page, 'system-disk execution_interval', '7');
        await console.restartServer(withToken('another'));
        await expect(page.getByLabel('Token')).toBeVisible();
        await enter(page, 'another');
        await expect(replicas(page)).toHaveValue('2');
        // It was in no draft: it says so, and stops the preview until it is sent.
        const interval = field(page, 'system-disk execution_interval');
        await expect(interval).toHaveValue('7');
        await expect(interval).toHaveAttribute('aria-invalid', 'true');
        await expect(previewButton(page)).toBeDisabled();
        await interval.press('Enter');
        await expect(interval).toHaveValue('7.0');
        await expect(interval).not.toHaveAttribute('aria-invalid');
        await preview(page);
        await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(1, 2));
        await expect(change(page, 'system-disk')).toContainText('from 5.0 to 7.0');
    });
});

test.describe('without the manifest extra', () => {
    test.use({ options: { server: CONTROL, withoutYaml: true } });

    test('the page says what to install, and the others work', async ({ page, console }) => {
        await page.goto(`${console.url}/manifest`);
        await expect(shown(page, /pip install "PyOrchestrate\[web,manifest\] @ git\+https:/)).toBeVisible();
        await expect(page.getByRole('heading', { level: 1 })).toHaveText('Manifest');
        await expect(previewButton(page)).toHaveCount(0);
        await pageLink(page, 'Overview').click();
        await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
        await expect(page.getByRole('banner')).not.toContainText('Not answering');
    });
});

test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 844 } });

    test('the first edit brings the button on top, and the field stays put', async ({
        page, console,
    }) => {
        await open(page, console);
        const form = page.getByRole('heading', { name: 'Deployments' });
        const top = async (of: ReturnType<typeof replicas>) => (await of.boundingBox())!.y;
        expect(await top(previewButton(page))).toBeGreaterThan(await top(form));
        await typeOver(page, 'system-disk replicas', '2');
        // On to another field, as a finger does: nothing may move under it.
        const interval = field(page, 'system-disk execution_interval');
        await interval.scrollIntoViewIfNeeded();
        const before = await top(interval);
        await interval.click();
        await expect(discardButton(page)).toBeAttached();
        await expect.poll(async () => Math.round(await top(interval) - before)).toBe(0);
        await expect(interval).toBeFocused();
        expect(await top(previewButton(page))).toBeLessThan(await top(form));
    });

    test('a click that the first edit would move does its work', async ({ page, console }) => {
        await open(page, console);
        await typeOver(page, 'system-disk replicas', '2');
        await pressThroughAnEdit(page, WORDS.preview);
        await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(1, 2));
        await expect(changes(page)).toHaveCount(1);
        // The button was at the end of the page: what it brought is on top.
        await expect(changes(page).first()).toBeInViewport();
    });

    test('a long preview is seen from its beginning', async ({ page, console }) => {
        await open(page, console);
        await set(page, 'disk-defaults min_free_percent', '12');
        await set(page, 'Worker slots', '4');
        await set(page, 'system-disk replicas', '2');
        await expect(discardButton(page)).toBeVisible();
        // The last field in use is in sight, under the button.
        await replicas(page).evaluate(input => input.scrollIntoView({ block: 'end' }));
        await expect(previewButton(page)).toBeInViewport();
        await previewButton(page).click();
        await expect(changes(page)).toHaveCount(4);
        await expect(page.getByRole('heading', { name: 'Changes', exact: true })).toBeInViewport();
        await expect(changes(page).first()).toBeInViewport();
    });

    test('the text being written stays where it is', async ({ page, console }) => {
        await open(page, console);
        await press(page, 'YAML');
        const lines = (await yaml(page).inputValue()).split('\n').length;
        await yaml(page).click({ position: { x: 60, y: 20 + 22 * (lines - 8) } });
        const top = async () => Math.round((await yaml(page).boundingBox())!.y);
        const before = await top();
        // Its beginning is above the screen, as when one writes near its end.
        expect(before).toBeLessThan(0);
        await page.keyboard.insertText('#');
        await expect(discardButton(page)).toBeAttached();
        await page.waitForTimeout(300);
        expect(await top()).toBe(before);
    });

    test('nothing is wider than the page', async ({ page, console }) => {
        await open(page, console);
        const width = () => page.evaluate(() => document.documentElement.scrollWidth);
        await set(page, 'system-disk limit', '[1, 2');
        await field(page, 'system-disk path').fill(`/${'a-very-long-name'.repeat(12)}`);
        await field(page, 'system-disk path').blur();
        await expectYaml(page, /a-very-long-name/);
        expect(await width()).toBe(390);
        await press(page, 'YAML');
        await expect(yaml(page)).toBeVisible();
        expect(await width()).toBe(390);
    });
});

test.describe('with values set in code', () => {
    test.use({ options: { server: CONTROL, program: CODE } });

    test('a value is taken from a ConfigMap, and given back', async ({ page, console }) => {
        await open(page, console, 'reporter replicas');
        await press(page, 'Use a value for reporter title');
        const title = field(page, 'reporter title');
        await expect(title).toBeEditable();
        await expect(title).toBeFocused();
        await press(page, 'Use a ConfigMap for reporter title');
        const source = field(page, 'ConfigMap for reporter title');
        await expect(source).toBeFocused();
        await source.selectOption({ label: 'shared.title' });
        await press(page, 'Take this value for reporter title');
        await expect(title).toHaveValue('shared.title');
        await expect(title).not.toBeEditable();
        await expect(title).toBeFocused();
        // Where it started from: there is no draft left.
        await expect(discardButton(page)).toBeHidden();
    });
});
