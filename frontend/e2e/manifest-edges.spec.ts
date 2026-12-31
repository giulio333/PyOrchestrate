// At the edges of the form no edit is lost or lands in the wrong place: answers that
// come late, are a refusal or never come, and hands that are quicker than them.
import type { Locator, Page } from '@playwright/test';
import {
    CODE, EXAMPLE, WORDS, applyElsewhere, cannotPreview, change, changed, discard, discardButton,
    elsewhere, expect, expectYaml, field, holdDrafts, line, open, press, preview, previewButton,
    replicas, scale, set, shown, stays, test, typeOver, unfold, yaml, openAdder,
} from './manifest-page';
import type { Console } from './server';

const DRAFT = '**/api/manifest/draft';
const LIMIT = 'system-disk min_free_percent';
const deploymentOf = (page: Page, service: string) => field(page, `${service} workload`);
const pathOf = (page: Page, address: string) => field(page, `Route ${address} path`);
/** The form that `Use a ConfigMap` opens. */
const source = (page: Page) => field(page, `ConfigMap for ${LIMIT}`);
const take = (page: Page) =>
    page.getByRole('button', { name: `Take this value for ${LIMIT}`, exact: true });
const write = (page: Page) =>
    page.getByRole('button', { name: `Write ${LIMIT} here`, exact: true });
const FIRST = 'disk-defaults.min_free_percent';

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: EXAMPLE } });

const refuse = (page: Page, detail: string) =>
    page.route(DRAFT, route => route.fulfill({ status: 400, json: { detail } }));
const lose = (page: Page) => page.route(DRAFT, route => route.abort());

/** As `holdDrafts`, but once released there is no answer. */
async function holdThenLose(page: Page): Promise<() => void> {
    let release = () => {};
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route(DRAFT, async route => {
        await gate;
        await route.abort();
    });
    return release;
}

async function leavePage(page: Page) {
    await page.getByRole('link', { name: 'History', exact: true }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'History' })).toBeVisible();
}
async function comeBack(page: Page) {
    await page.getByRole('link', { name: 'Manifest', exact: true }).click();
    await unfold(page);
}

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
            () => press(page, `Use a value for ${LIMIT}`),
            async () => {
                await press(page, `Use a ConfigMap for ${LIMIT}`);
                await source(page).selectOption({ label: FIRST });
                await take(page).click();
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
        await openAdder(page, 'Add value to disk-defaults');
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
        await press(page, 'Use a ConfigMap for system-disk min_free_percent');
        await lose(page);
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
        await leavePage(page);
        await comeBack(page);
        await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
        await expect(source(page).locator('option:checked')).toHaveText(FIRST);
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

test.describe('a value of a ConfigMap', () => {
    /** One written here, and the form to take it from a ConfigMap instead, open. */
    async function openPicker(page: Page) {
        await press(page, `Use a value for ${LIMIT}`);
        await expect(field(page, LIMIT)).toBeEditable();
        await set(page, LIMIT, '7');
        await expect(field(page, LIMIT)).toHaveValue('7.0');
        await press(page, `Use a ConfigMap for ${LIMIT}`);
        await expect(source(page)).toBeFocused();
    }

    /** The same, with a choice that got no answer; the server is back. */
    async function loseSource(page: Page) {
        await openPicker(page);
        await lose(page);
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
        await expect(source(page)).toBeEnabled();
        await page.unroute(DRAFT);
    }

    /** It is there as it was written, in the field and in the YAML, and can be previewed. */
    async function expectWritten(page: Page, value: string) {
        await expect(field(page, LIMIT)).toHaveValue(value);
        await stays(page, async () => await field(page, LIMIT).isEditable()
            && await field(page, LIMIT).inputValue() === value);
        await expect(previewButton(page)).toBeEnabled();
        await expectYaml(page, new RegExp(`min_free_percent: ${value}\n`));
    }

    /** A second one, beside that of the example. */
    const addZone = (console: Console) => applyElsewhere(console,
        [{ op: 'set', path: ['configMaps', 'disk-defaults', 'zone'], text: '99.0' }]);

    /** How many edits are sent from now on. */
    function countEdits(page: Page): () => number {
        let sent = 0;
        page.on('request', request => { sent += request.url().endsWith('/draft') ? 1 : 0; });
        return () => sent;
    }

    test('is taken with a key pressed once more, which changes nothing', async ({
        page, console,
    }) => {
        await addZone(console);
        await open(page, console);
        await openPicker(page);
        await source(page).selectOption({ label: 'disk-defaults.zone' });
        const release = await holdDrafts(page);
        await page.keyboard.press('Tab');
        await expect(take(page)).toBeFocused();
        await page.keyboard.press('Enter');
        for (const wait of [take(page), write(page)]) {
            await expect(wait).toHaveAttribute('aria-disabled', 'true');
        }
        await expect(source(page)).toBeDisabled();
        await page.keyboard.press('Tab');
        await expect(write(page)).toBeFocused();
        await page.keyboard.press('Enter');
        await expect(source(page)).toBeVisible();
        release();
        const value = field(page, LIMIT);
        await expect(value).toHaveValue('disk-defaults.zone');
        await expect(value).toBeFocused();
        await page.keyboard.press('Enter');
        await stays(page, async () => await value.inputValue() === 'disk-defaults.zone');
        await expectYaml(page, /configMap: disk-defaults\n +key: zone\n/);
        await expectYaml(page, /min_free_percent: 99/, false);
    });

    test('is taken once by a double click', async ({ page, console }) => {
        await applyElsewhere(console,
            [{ op: 'set', path: ['configMaps', 'disk-defaults', 'home'], string: '/usr' }]);
        await open(page, console);
        // The first field stays in its place once it is taken, and so do its buttons.
        const first = 'system-disk path';
        await press(page, `Use a ConfigMap for ${first}`);
        await field(page, `ConfigMap for ${first}`)
            .selectOption({ label: 'disk-defaults.home' });
        const button = page.getByRole('button',
            { name: `Take this value for ${first}`, exact: true });
        const [x, y] = [40, 8];
        await button.hover({ position: { x, y } });
        const box = (await button.boundingBox())!;
        await page.mouse.down();
        await page.mouse.up();
        // Under the pointer there is by now the button that would write the value here.
        await expect.poll(() => page.evaluate(([left, top]) =>
            document.elementFromPoint(left!, top!)?.getAttribute('aria-label'),
        [box.x + x, box.y + y])).toBe(`Use a value for ${first}`);
        await page.mouse.down({ clickCount: 2 });
        await page.mouse.up({ clickCount: 2 });
        const value = field(page, first);
        await stays(page, async () => !await value.isEditable()
            && await value.inputValue() === 'disk-defaults.home');
        await expectYaml(page, /path:\n +configMap: disk-defaults\n +key: home\n/);
    });

    test('can be looked for by its name, and another chosen before it is taken', async ({
        page, console,
    }) => {
        await addZone(console);
        await open(page, console);
        await openPicker(page);
        const sent = countEdits(page);
        await expect(source(page).locator('option:checked')).toHaveText(FIRST);
        // The first letters are of the other one too.
        await page.keyboard.type('disk-defaults.z', { delay: 50 });
        await expect(source(page).locator('option:checked')).toHaveText('disk-defaults.zone');
        await source(page).selectOption({ label: FIRST });
        await source(page).selectOption({ label: 'disk-defaults.zone' });
        await replicas(page).click();
        await page.waitForTimeout(300);
        expect(sent()).toBe(0);
        await take(page).click();
        await expect(field(page, LIMIT)).toHaveValue('disk-defaults.zone');
        await expect(field(page, LIMIT)).toBeFocused();
        expect(sent()).toBe(1);
        await expect(page.getByRole('alert')).toHaveCount(0);
        await expectYaml(page, /configMap: disk-defaults\n +key: zone\n/);
    });

    test('cannot be taken once it is gone', async ({ page, console }) => {
        await addZone(console);
        await open(page, console);
        await openPicker(page);
        await source(page).selectOption({ label: 'disk-defaults.zone' });
        await expect(take(page)).not.toHaveAttribute('aria-disabled');
        await press(page, 'Remove zone from disk-defaults');
        await expect(take(page)).toHaveAttribute('aria-disabled', 'true');
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await expect(field(page, LIMIT)).toHaveValue(FIRST);
    });

    for (const how of ['mouse', 'keyboard']) {
        test(`without an answer gives way to what is written here, with the ${how}`, async ({
            page, console,
        }) => {
            await open(page, console);
            await loseSource(page);
            const sent = countEdits(page);
            await source(page).focus();
            if (how === 'mouse') await write(page).click();
            else {
                await page.keyboard.press('Tab');
                await page.keyboard.press('Tab');
                // As long as a hand takes, and longer than an answer.
                await page.waitForTimeout(300);
                await page.keyboard.press('Enter');
            }
            await expect(field(page, LIMIT)).toBeFocused();
            await expectWritten(page, '7.0');
            expect(sent()).toBe(0);
        });
    }

    test('without an answer stays, says how to send it again, and is taken then', async ({
        page, console,
    }) => {
        await open(page, console);
        await loseSource(page);
        await expectKept(page, source(page), '["disk-defaults","min_free_percent"]',
            'does not answer. Press Take this value to send it again$');
        // Leaving it sends nothing.
        const sent = countEdits(page);
        await source(page).focus();
        await replicas(page).click();
        await page.waitForTimeout(300);
        expect(sent()).toBe(0);
        await take(page).press('Enter');
        await expect(field(page, LIMIT)).toHaveValue(FIRST);
        await expect(field(page, LIMIT)).toBeFocused();
        await expect(previewButton(page)).toBeEnabled();
    });

    test('without an answer is forgotten by another choice', async ({ page, console }) => {
        await applyElsewhere(console,
            [{ op: 'set', path: ['configMaps', 'disk-defaults', 'home'], string: '/usr' }]);
        await open(page, console);
        await loseSource(page);
        const release = await holdDrafts(page);
        await set(page, 'temp-disk replicas', '2');
        await source(page).selectOption({ label: 'disk-defaults.home' });
        // At once, whatever else is on its way.
        await expect(source(page)).not.toHaveAttribute('aria-invalid');
        await write(page).click();
        await expect(field(page, LIMIT)).toBeFocused();
        release();
        await expectWritten(page, '7.0');
        await expectYaml(page, /replicas: 2/);
    });

    test('lost leaves the last value written, however late its answer', async ({
        page, console,
    }) => {
        await open(page, console);
        await openPicker(page);
        await write(page).click();
        let release = () => {};
        const gate = new Promise<void>(resolve => { release = resolve; });
        await page.route(DRAFT, async route => {
            await gate;
            const { edits } = route.request().postDataJSON() as { edits: { path: string[] }[] };
            await (edits.some(({ path }) => path.includes('configRefs'))
                ? route.abort() : route.continue());
        });
        // All of it before the first answer.
        await field(page, LIMIT).fill('8');
        await press(page, `Use a ConfigMap for ${LIMIT}`);
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await write(page).click({ force: true });
        await expect(source(page)).toBeVisible();
        release();
        await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
        await write(page).click();
        await expectWritten(page, '8.0');
    });

    test('not taken yet leaves the last value written, however late its answer', async ({
        page, console,
    }) => {
        await open(page, console);
        await openPicker(page);
        await write(page).click();
        const release = await holdDrafts(page);
        await field(page, LIMIT).fill('8');
        await press(page, `Use a ConfigMap for ${LIMIT}`);
        await source(page).selectOption({ label: FIRST });
        await write(page).click();
        await expect(field(page, LIMIT)).toBeFocused();
        release();
        await expectWritten(page, '8.0');
    });

    for (const lost of [false, true]) {
        test(`on its way is waited for after a visit to another page, ${
            lost ? 'and lost' : 'and taken'}`, async ({ page, console }) => {
            await open(page, console);
            await openPicker(page);
            const release = await (lost ? holdThenLose(page) : holdDrafts(page));
            await source(page).selectOption({ label: FIRST });
            await take(page).click();
            await leavePage(page);
            await comeBack(page);
            await expect(source(page)).toBeDisabled();
            await expect(source(page).locator('option:checked')).toHaveText(FIRST);
            await expect(take(page)).toHaveAttribute('aria-disabled', 'true');
            await write(page).click({ force: true });
            await stays(page, () => source(page).isVisible());
            release();
            if (!lost) {
                await expect(field(page, LIMIT)).toHaveValue(FIRST);
                await expectYaml(page, /min_free_percent: 7/, false);
                return;
            }
            await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
            await write(page).click();
            await expectWritten(page, '7.0');
        });
    }

    test('lost while another page is shown can be taken again', async ({ page, console }) => {
        await open(page, console);
        await openPicker(page);
        const release = await holdThenLose(page);
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await leavePage(page);
        const failed = page.waitForEvent('requestfailed');
        release();
        await failed;
        await page.unroute(DRAFT);
        await comeBack(page);
        await expect(source(page)).toHaveAttribute('aria-invalid', 'true');
        await expect(source(page)).toBeEnabled();
        await take(page).click();
        await expect(field(page, LIMIT)).toHaveValue(FIRST);
        await expect(previewButton(page)).toBeEnabled();
    });

    test('taken while the YAML is looked at leaves no form open behind', async ({
        page, console,
    }) => {
        await open(page, console);
        await openPicker(page);
        const release = await holdDrafts(page);
        await source(page).selectOption({ label: FIRST });
        await take(page).click();
        await press(page, 'YAML');
        release();
        await expect(yaml(page)).toHaveValue(/configRefs:\n +min_free_percent:[^]*configRefs:/);
        const text = changed(await yaml(page).inputValue(), `execution_interval: 5.0
    configRefs:
      min_free_percent:
        configMap: disk-defaults
`, `execution_interval: 5.0
      min_free_percent: 8.0
`);
        await yaml(page).fill(text);
        await press(page, 'Form');
        await expect(field(page, LIMIT)).toHaveValue('8.0');
        await expect(source(page)).toHaveCount(0);
    });
});

test.describe('with values set in code', () => {
    test.use({ options: { server: ['--allow-control'], program: CODE } });

    test('one kept is not set by what was being typed', async ({ page, console }) => {
        await open(page, console, 'reporter replicas');
        await press(page, 'Use a value for reporter interval');
        await typeOver(page, 'reporter interval', '7');
        const release = await holdDrafts(page);
        await press(page, 'Keep the value of reporter interval');
        release();
        const instead = page.getByRole('button',
            { name: 'Use a value for reporter interval', exact: true });
        await expect(instead).toBeFocused();
        await expect(discardButton(page)).toBeHidden();
        await expectYaml(page, /interval/, false);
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
        await line(page, '/disk/system').last().click();
        await expect(replicas(page)).toBeEnabled();
        await pathOf(page, '/disk/system').last().fill('/other');
        await pathOf(page, '/disk/system').last().blur();
        await expectYaml(page, /\/disk\/system\n +service: system-disk\n/);
        await expectYaml(page, /\/other\n +service: temp-disk\n/);
    });
});
