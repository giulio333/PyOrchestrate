// What the page takes care of, beyond what it shows.
import type { Page } from '@playwright/test';
import {
    CODE, CODE_WITH_ROUTES, CODE_WITHOUT_ROUTES, EXAMPLE, WORDS, applyButton, applyElsewhere,
    cannotApply, cannotPreview, change, changed, changes, discardButton, download, elsewhere, expect,
    expectYaml, field, holdReadings, line, open, press, preview, previewButton, replicas, running,
    scale, set, shown, stays, test, together, yaml, openAdder,
} from './manifest-page';
import type { Console } from './server';

const CONTROL = ['--allow-control'];
const confirm = (page: Page) => page.getByRole('checkbox', { name: WORDS.confirm });
const remove = (page: Page, name: string) =>
    page.getByRole('button', { name: `Remove ${name}`, exact: true });

async function apply(page: Page) {
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    await expect(replicas(page).or(field(page, 'reporter replicas'))).toBeEnabled();
}

/** On a gateway that runs, and that the configuration does not name. */
async function addFirstRoute(page: Page, console: Console) {
    await openAdder(page, 'Add Route');
    await field(page, 'New Route path').fill('/first');
    await press(page, 'Add Route');
    await page.getByRole('checkbox', { name: 'status', exact: true }).check();
    await preview(page);
    await apply(page);
    expect((await running(console)).yaml).toContain('/first');
}

test.describe.configure({ timeout: 60_000 });

test.describe('what the page takes care of', () => {
    test.use({ options: { server: CONTROL, program: EXAMPLE } });

    test('the title keeps the focus once the configuration is read', async ({
        page, console,
    }) => {
        await page.goto(console.url);
        const link = page.getByRole('navigation').getByRole('link', { name: 'Manifest' });
        const [read] = await Promise.all([holdReadings(page), link.click()]);
        const title = page.getByRole('heading', { level: 1, name: 'Manifest' });
        await expect(page.getByText('Reading the configuration')).toBeVisible();
        await expect(title).toBeFocused();
        read();
        await expect(line(page, 'system-disk', 'Deployments')).toBeVisible();
        await expect(title).toBeFocused();
    });

    test('a confirmed removal is applied, and asked about anew each time', async ({
        page, console,
    }) => {
        await open(page, console);
        await press(page, 'Remove Route /disk/temp');
        await preview(page);
        await confirm(page).check();
        await expect(applyButton(page)).toBeEnabled();
        await set(page, 'system-disk replicas', '2');
        await preview(page);
        await expect(confirm(page)).not.toBeChecked();
        await cannotApply(page);
        await confirm(page).check();
        await apply(page);
        const after = await running(console);
        expect(after.yaml).toContain('/disk/system');
        expect(after.yaml).not.toContain('/disk/temp');
    });

    test('removing a Deployment removes what needs it', async ({ page, console }) => {
        await open(page, console);
        await press(page, 'Remove Deployment temp-disk');
        await expectYaml(page, /temp/, false);
        await expect(previewButton(page)).toBeEnabled();
        await preview(page);
        // The Deployment, its Service and its Route.
        await expect(changes(page)).toHaveCount(3);
        await expect(change(page, '/disk/temp')).toContainText(WORDS.removed);
        await confirm(page).check();
        await apply(page);
        expect((await running(console)).yaml).not.toContain('temp');
    });

    test('a value with a line break keeps it', async ({ page, console }) => {
        const note = 'first line\nsecond line';
        await applyElsewhere(console,
            [{ op: 'set', path: ['configMaps', 'disk-defaults', 'note'], string: note }]);
        await open(page, console);
        await expect(field(page, 'disk-defaults note')).toHaveValue(note);
        await set(page, 'system-disk replicas', '2');
        await expectYaml(page, /replicas: 2/);
        await expect(field(page, 'disk-defaults note')).toHaveValue(note);
        await preview(page);
        await expect(changes(page)).toHaveCount(1);
        await apply(page);
        const { view } = await running(console);
        expect(view.configMaps?.['disk-defaults']?.note).toEqual({ string: note });
    });

    test('a change made elsewhere after the preview refuses the apply', async ({
        page, console,
    }) => {
        await open(page, console);
        await set(page, 'system-disk replicas', '2');
        await preview(page);
        // The page must not learn of the change before Apply is pressed.
        const release = await holdReadings(page);
        await scale(console, 3);
        await applyButton(page).click();
        await expect(shown(page, /Something else changed the orchestrator/).first())
            .toBeVisible();
        release();
        await expect(elsewhere(page).last()).toHaveText(WORDS.elsewhere(1, 3));
        await expectYaml(page, /replicas: 2/);
        await preview(page);
        await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(3, 2));
        await apply(page);
    });

    test('nothing can be edited until the applied state is read back', async ({
        page, console,
    }) => {
        await open(page, console);
        await set(page, 'system-disk replicas', '2');
        await preview(page);
        const release = await holdReadings(page);
        const answered = page.waitForResponse('**/api/manifest/apply');
        await applyButton(page).click();
        expect((await answered).ok()).toBe(true);
        await stays(page, async () => !await replicas(page).isEditable());
        release();
        await expect(replicas(page)).toBeEditable();
        await expect(replicas(page)).toHaveValue('2');
    });

    test('a draft that someone else applied goes away', async ({ page, console }) => {
        await open(page, console);
        await set(page, 'system-disk replicas', '2');
        await expect(discardButton(page)).toBeVisible();
        await scale(console, 2);
        await expect(discardButton(page)).toBeHidden();
        await expect(elsewhere(page)).toHaveCount(0);
        await expect(replicas(page)).toHaveValue('2');
    });

    test('a draft brought back by hand goes away, however it is written', async ({
        page, console,
    }) => {
        const first = '  system-disk:\n    workload: system-disk\n';
        const second = '  temp-disk:\n    workload: temp-disk\n';
        await open(page, console);
        await press(page, 'YAML');
        await expect(yaml(page)).toHaveValue(/version: 1/);
        const text = await yaml(page).inputValue();
        // The Services the other way round, and one more replica.
        await yaml(page).fill(changed(changed(text, first + second, second + first),
            'replicas: 1', 'replicas: 2'));
        await press(page, 'Form');
        await expect(replicas(page)).toHaveValue('2');
        await expect(discardButton(page)).toBeVisible();
        await set(page, 'system-disk replicas', '1');
        await expect(discardButton(page)).toBeHidden();
        await press(page, 'YAML');
        await expect(yaml(page)).toHaveValue(text);
    });

    test.describe('without --allow-control', () => {
        test.use({ options: { server: [], program: EXAMPLE } });

        test('nothing can be previewed, the page says why, the YAML downloads', async ({
            page, console,
        }) => {
            await open(page, console);
            await expect(shown(page,
                /Start pyorchestrate-web with --allow-control to change anything/).first())
                .toBeVisible();
            await cannotPreview(page);
            expect(await download(page)).toContain('system-disk:');
        });
    });

    test.describe('with values set in code', () => {
        test.use({ options: { server: CONTROL, program: CODE } });

        test('one can be replaced, taken back, and survives an apply', async ({
            page, console,
        }) => {
            // A whole number for a float: a choice that no manifest writes as it is.
            const inCode = () => together(page, /\binterval\b/, /\b5\b/, /set in code/i);
            await open(page, console, 'reporter replicas');
            await inCode();
            await press(page, 'Use a value for reporter interval');
            await expect(field(page, 'reporter interval')).toBeEditable();
            await expect(field(page, 'reporter interval')).toBeFocused();
            await press(page, 'Keep the value of reporter interval');
            await inCode();
            await expectYaml(page, /interval/, false);
            await set(page, 'reporter replicas', '2');
            await preview(page);
            await apply(page);
            await inCode();
            await together(page, /output_dir/, /\/data/, /set in code/i);
            const config = ['deployments', 'reporter', 'config'];
            expect((await running(console)).code_only).toEqual(expect.arrayContaining([
                { path: [...config, 'interval'], text: '5' },
                { path: [...config, 'output_dir'], text: '"/data"' },
            ]));
        });
    });

    test.describe('with Routes set in code', () => {
        test.use({ options: { server: CONTROL, program: CODE_WITH_ROUTES } });

        test('they survive the removal of all the others', async ({ page, console }) => {
            const kept = ['gateway', 'routes', 'reporter.localhost'];
            await open(page, console, 'reporter replicas');
            await expect(remove(page, 'Route /status')).toBeVisible();
            await press(page, 'Remove Route /status');
            await expectYaml(page, /\/status/, false);
            await preview(page);
            await expect(changes(page)).toHaveCount(1);
            await confirm(page).check();
            await apply(page);
            const after = await running(console);
            expect(after.yaml).not.toContain('/status');
            expect(after.code_only.map(item => item.path)).toContainEqual(kept);
            await addFirstRoute(page, console);
        });
    });

    test.describe('with a gateway that has no Route', () => {
        test.use({ options: { server: CONTROL, program: CODE_WITHOUT_ROUTES } });

        test('the first one is added without a restart', async ({ page, console }) => {
            await open(page, console, 'reporter replicas');
            await addFirstRoute(page, console);
        });

        test('taken back before an apply, it leaves nothing', async ({ page, console }) => {
            await open(page, console, 'reporter replicas');
            await openAdder(page, 'Add Route');
            await field(page, 'New Route path').fill('/first');
            await press(page, 'Add Route');
            await expect(discardButton(page)).toBeVisible();
            await press(page, 'Remove Route /first');
            await expect(discardButton(page)).toBeHidden();
        });
    });

    test.describe('without a gateway', () => {
        test.use({ options: { server: CONTROL, program: CODE } });

        test('it says that it is off, and takes no Route', async ({ page, console }) => {
            await open(page, console, 'reporter replicas');
            await expect(shown(page, /The HTTP gateway is off/)).toBeVisible();
            await expect(page.getByRole('button', { name: 'Add Route' })).toBeHidden();
        });
    });
});
