// The page that changes a running system: what it promises, as a person sees it.
import {
    CODE, EXAMPLE, WORDS, applyButton, cannotApply, cannotPreview, change, changed, changes,
    discard, discardButton, download, elsewhere, expect, expectYaml, field, holdDrafts, open,
    press, pressThroughAnEdit, preview, previewButton, replicas, scale, set, shown, test, typeOver,
    yaml, heard, together,
    running, openAdder,
} from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: EXAMPLE } });

test('an edit is previewed before it can be applied', async ({ page, console }) => {
    await open(page, console);
    await cannotApply(page);
    await set(page, 'system-disk replicas', '2');
    await expectYaml(page, /replicas: 2/);
    await expectYaml(page, /min_free_percent: 10\.0/);
    await cannotApply(page);
    await preview(page);
    await expect(changes(page)).toHaveCount(1);
    await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(1, 2));
    await expect(change(page, 'system-disk')).toContainText(WORDS.changed);
    await expect(change(page, 'system-disk')).not.toContainText(WORDS.removed);
    await expect(applyButton(page)).toBeEnabled();
    await set(page, 'system-disk execution_interval', '7');
    await expectYaml(page, /execution_interval: 7\.0/);
    await cannotApply(page);
    await discard(page);
});

test('without a draft the page follows the orchestrator', async ({ page, console }) => {
    await open(page, console);
    await scale(console, 2);
    await expect(replicas(page)).toHaveValue('2');
    await expect(elsewhere(page)).toHaveCount(0);
    await scale(console, 1);
    await expect(replicas(page)).toHaveValue('1');
});

test('a draft survives a change made elsewhere', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await preview(page);
    await expect(applyButton(page)).toBeEnabled();
    await scale(console, 3);
    await expect(elsewhere(page)).toHaveText([WORDS.elsewhere(1, 3)]);
    await expectYaml(page, /replicas: 2/);
    await cannotApply(page);
    await preview(page);
    await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(3, 2));
    await expect(applyButton(page)).toBeEnabled();
    await discard(page);
    await expect(replicas(page)).toHaveValue('3');
});

test('a value being typed is not overwritten', async ({ page, console }) => {
    await open(page, console);
    await scale(console, 3);
    await expect(replicas(page)).toHaveValue('3');
    await typeOver(page, 'system-disk replicas', '27');
    await scale(console, 1);
    await expect(elsewhere(page)).not.toHaveCount(0);
    await expect(replicas(page)).toHaveValue('27');
    // What is still being typed is not a draft yet.
    await expect(discardButton(page)).toBeHidden();
    await set(page, 'system-disk replicas', '2');
    await expectYaml(page, /replicas: 2/);
    await preview(page);
    await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(1, 2));
    await discard(page);
});

test('removals need a confirmation', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'Remove Route /disk/temp');
    await expectYaml(page, /\/disk\/temp/, false);
    await preview(page);
    await expect(change(page, '/disk/temp')).toContainText(WORDS.removed);
    await expect(change(page, '/disk/temp')).toContainText(/route/i);
    await cannotApply(page);
    await page.getByRole('checkbox', { name: WORDS.confirm }).check();
    await expect(applyButton(page)).toBeEnabled();
    await discard(page);
});

test('invalid YAML keeps the text and turns the form off', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'YAML');
    await expect(yaml(page)).toHaveValue(/version: 1/);
    const text = await yaml(page).inputValue();
    await expect(previewButton(page)).toBeEnabled();
    const broken = changed(text, 'version: 1', 'version: 1\nversion: 1');
    await yaml(page).fill(broken);
    await expect(shown(page, /^line 2, column 1/).first()).toBeVisible();
    await cannotPreview(page);
    await press(page, 'Form');
    // Not one field: the whole form.
    const controls = [replicas(page), field(page, 'system-disk agent'),
        page.getByRole('checkbox', { name: 'status' }).first(),
        page.getByRole('button', { name: 'Remove Route /disk/temp', exact: true }),
        page.getByRole('button', { name: 'Add Deployment', exact: true })];
    for (const control of controls) await expect(control).toBeDisabled();
    await press(page, 'YAML');
    await expect(yaml(page)).toHaveValue(broken);
    await yaml(page).fill(text);
    await press(page, 'Form');
    for (const control of controls) await expect(control).toBeEnabled();
    await expect(discardButton(page)).toBeHidden();
});

test('a resource can be added and a reference replaced by a value', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'Use a value for system-disk min_free_percent');
    await expect(field(page, 'system-disk min_free_percent')).toBeVisible();
    await openAdder(page, 'Add Deployment');
    await field(page, 'New Deployment name').fill('extra');
    await press(page, 'Add Deployment');
    await expect(field(page, 'extra replicas')).toBeVisible();
    await preview(page);
    await expect(change(page, 'extra')).toContainText(WORDS.added);
    await expect(change(page, 'system-disk')).toContainText('config source changed');
    await discard(page);
});

test('a button pressed right after an edit does its work', async ({ page, console }) => {
    await open(page, console);
    // A click that lands while the edit it causes is still unanswered.
    await typeOver(page, 'disk-defaults min_free_percent', '12');
    const release = await holdDrafts(page);
    await previewButton(page).click();
    release();
    await expect(change(page, 'disk-defaults')).toContainText(WORDS.changed);
    await discard(page);
    await expect(field(page, 'disk-defaults min_free_percent')).toHaveValue('10.0');
    // And one during which the answer arrives.
    await typeOver(page, 'system-disk replicas', '2');
    await pressThroughAnEdit(page, WORDS.preview);
    await expect(change(page, 'system-disk')).toContainText(WORDS.replicas(1, 2));
    await typeOver(page, 'system-disk replicas', '1');
    await pressThroughAnEdit(page, 'Remove Route /disk/temp');
    await expectYaml(page, /\/disk\/temp/, false);
    await discard(page);
});

test('text in a form to add something is never lost', async ({ page, console }) => {
    await open(page, console);
    const name = field(page, 'New ConfigMap name');
    await openAdder(page, 'Add ConfigMap');
    await typeOver(page, 'New ConfigMap name', 'colors');
    await scale(console, 2);
    await expect(replicas(page)).toHaveValue('2');
    await scale(console, 1);
    await expect(replicas(page)).toHaveValue('1');
    await page.keyboard.insertText('-2');
    await expect(name).toHaveValue('colors-2');
});

test('a new value is stored as it was typed', async ({ page, console }) => {
    await open(page, console);
    const fill = async (name: string, value: string) => {
        await openAdder(page, 'Add ConfigMap');
        await field(page, 'New ConfigMap name').fill(name);
        await field(page, 'New ConfigMap first key').fill('key');
        await field(page, 'New ConfigMap value').fill(value);
        await press(page, 'Add ConfigMap');
    };
    // A string is quoted where YAML would read something else; data is left plain.
    for (const [name, value, written] of [
        ['color', '#ff0000', /color:\n +key: '#ff0000'\n/],
        ['note', 'note: x # y', /note:\n +key: 'note: x # y'\n/],
        ['ratio', '2.5', /ratio:\n +key: 2\.5\n/],
        ['sizes', '[1, 2.0]', /sizes:\n +key:\n +- 1\n +- 2\.0\n/],
    ] as const) {
        await fill(name, value);
        await expect(field(page, `${name} key`)).toBeVisible();
        await expectYaml(page, written);
    }
    // Sent, each form is its button again.
    const name = field(page, 'New ConfigMap name');
    await expect(name).toHaveCount(0);
    // The same name again would replace what is there.
    await fill('color', 'red');
    await expect.poll(async () => {
        const refusal = await name.evaluate(input => (input as HTMLInputElement).validationMessage);
        return refusal || (await page.getByText(/already/).allInnerTexts()).join();
    }).toMatch(/already/);
    await expectYaml(page, /#ff0000/);
    await discard(page);
});

test('a form to add something is a button until it is asked for', async ({ page, console }) => {
    await open(page, console);
    const name = field(page, 'New ConfigMap name');
    const opener = page.getByRole('button', { name: 'Add ConfigMap', exact: true });
    await expect(name).toHaveCount(0);
    await opener.click();
    await expect(name).toBeFocused();
    // Erased, it stays where it is.
    await name.fill('colors');
    await name.fill('');
    await expect(name).toBeFocused();
    await name.fill('colors');
    await press(page, 'Cancel Add ConfigMap');
    await expect(name).toHaveCount(0);
    await expect(opener).toBeFocused();
    await opener.click();
    await expect(name).toHaveValue('');
});

test('quick edits build on each other', async ({ page, console }) => {
    await open(page, console);
    const release = await holdDrafts(page);
    await press(page, 'Remove Route /disk/system');
    await press(page, 'Remove Route /disk/temp');
    release();
    await expectYaml(page, /disk.(system|temp)\n/, false);
    await discard(page);
});

test('typing in the YAML view is not overwritten by an earlier edit', async ({ page, console }) => {
    await open(page, console);
    const release = await holdDrafts(page);
    await set(page, 'system-disk replicas', '2');
    await press(page, 'YAML');
    await expect(yaml(page)).not.toBeEditable();
    release();
    await expect(yaml(page)).toBeEditable();
    await expect(yaml(page)).toHaveValue(/replicas: 2/);
    await press(page, 'Form');
    await discard(page);
});

test('a draft that could not be checked is checked again', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'YAML');
    await expect(yaml(page)).toHaveValue(/maxWorkers: 3/);
    const text = await yaml(page).inputValue();
    await page.route('**/api/manifest/draft', route => route.abort());
    await yaml(page).fill(changed(text, 'maxWorkers: 3', 'maxWorkers: 4'));
    const unanswered = shown(page, /The web server does not answer/);
    await expect(unanswered.first()).toBeVisible();
    await cannotPreview(page);
    await page.unroute('**/api/manifest/draft');
    await expect(unanswered).toHaveCount(0);
    await expect(previewButton(page)).toBeEnabled();
    await discard(page);
});

test('a refused value stays where it was typed', async ({ page, console }) => {
    await open(page, console);
    const limit = field(page, 'system-disk limit');
    await expect(previewButton(page)).toBeEnabled();
    await set(page, 'system-disk limit', '[1, 2');
    await expect(limit).toHaveAttribute('aria-invalid', 'true');
    const reason = shown(page, /expected ',' or '\]'/).first();
    await expect(reason).toBeVisible();
    await set(page, 'system-disk replicas', '2');
    await expectYaml(page, /replicas: 2/);
    await expect(limit).toHaveValue('[1, 2');
    await expect(limit).toHaveAttribute('aria-invalid', 'true');
    await expect(reason).toBeVisible();
    await cannotPreview(page);
    await discard(page);
    await expect(limit).toHaveValue('');
});

test('a value set back to the original leaves no draft and no notice', async ({ page, console }) => {
    await open(page, console);
    await typeOver(page, 'system-disk replicas', '27');
    await scale(console, 2);
    await expect(elsewhere(page)).not.toHaveCount(0);
    await typeOver(page, 'system-disk replicas', '1');
    await replicas(page).blur();
    await expect(elsewhere(page)).toHaveCount(0);
    await expect(replicas(page)).toHaveValue('2');
    await expect(discardButton(page)).toBeHidden();
    await scale(console, 1);
    await expect(replicas(page)).toHaveValue('1');
    await set(page, 'system-disk limit', '3');
    await expectYaml(page, /limit: 3/);
    await expect(discardButton(page)).toBeVisible();
    await set(page, 'system-disk limit', '');
    await expect(discardButton(page)).toBeHidden();
});

test('odd content does not stop the page', async ({ page, console }) => {
    await open(page, console);
    await press(page, 'YAML');
    await expect(yaml(page)).toHaveValue(/- status/);
    const text = await yaml(page).inputValue();
    const checked = page.waitForResponse('**/api/manifest/draft');
    await yaml(page).fill(
        changed(changed(text, '- status', '-'), 'agent: DiskMonitor', 'agent: constructor'));
    await checked;
    await press(page, 'Form');
    await expect(field(page, 'system-disk agent')).toHaveValue('constructor');
    await expect(field(page, 'Worker slots')).toBeEnabled();
    await set(page, 'Worker slots', '4');
    await expectYaml(page, /maxWorkers: 4/);
    await scale(console, 2);
    await expect(elsewhere(page).last()).toHaveText(WORDS.elsewhere(1, 2));
    await scale(console, 1);
    await expect(elsewhere(page).last()).toHaveText(WORDS.elsewhere(2, 1));
    await discard(page);
    await expect(replicas(page)).toHaveValue('1');
});

test('applying rolls the replicas out and can be reverted', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'disk-defaults min_free_percent', '12');
    await set(page, 'system-disk replicas', '2');
    await expectYaml(page, /min_free_percent: 12\.0[^]*replicas: 2/);
    await preview(page);
    await expect(change(page, 'disk-defaults')).toContainText(WORDS.changed);
    await expect(change(page, 'disk-defaults')).not.toContainText(WORDS.removed);
    const { generation } = await running(console);
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    // Without a draft, what the page shows is what it has read, not what was asked.
    await expect(discardButton(page)).toBeHidden();
    await expect(replicas(page)).toBeEnabled();
    await expect(replicas(page)).toHaveValue('2');
    await expect(page.getByText('2 ready', { exact: true })).toBeVisible();
    const after = (await running(console)).generation;
    expect(after).toBeGreaterThan(generation);
    await expect.poll(() => heard(page)).toMatch(new RegExp(`Generation ${after}\\b`));
    await expect(elsewhere(page)).toHaveCount(0);
    await press(page, 'Load previous version');
    await expectYaml(page, /min_free_percent: 10\.0/);
    await preview(page);
    await expect(change(page, 'system-disk').filter({ hasText: WORDS.replicas(2, 1) }))
        .toHaveCount(1);
    await discard(page);
});

test('an orchestrator that stops and starts again is noticed', async ({ page, console }) => {
    await open(page, console);
    await scale(console, 2);
    await expect(replicas(page)).toHaveValue('2');
    await console.stopEngine();
    const offline = shown(page, /last known state/);
    await expect(offline.first()).toBeVisible();
    await console.startEngine();
    await expect(offline).toHaveCount(0);
    await expect(replicas(page)).toHaveValue('1');
    await expect.poll(() => heard(page)).toMatch(/Generation 1\b/);

    // Another one at the same generation, so only its identity tells.
    await set(page, 'system-disk replicas', '2');
    await preview(page);
    await expect(applyButton(page)).toBeEnabled();
    await console.startEngine();
    await expect(shown(page, /The orchestrator was started again/).first()).toBeVisible();
    expect((await running(console)).generation).toBe(1);
    await cannotApply(page);
    await expectYaml(page, /replicas: 2/);
});

test.describe('an orchestrator configured by code', () => {
    test.use({ options: { server: ['--allow-control'], program: CODE } });

    test('what only code can set is shown as text and never lost', async ({ page, console }) => {
        await open(page, console, 'reporter replicas');
        await together(page, /output_dir/, /\/data/, /set in code/i);
        await expect(field(page, 'reporter output_dir')).toHaveCount(0);
        await together(page, /nightly/, /running/i, /manage here/i);
        await expect(field(page, 'shared title')).toHaveValue('<img src=x onerror=alert(1)>');
        await expect(page.locator('img[src="x"]')).toHaveCount(0);
        expect(await page.content()).not.toContain('default-secret');
        const text = await download(page);
        expect(text.startsWith('# Not in this file, set in code:\n'), text).toBe(true);
        expect(text).toMatch(/# {3}"deployments\.reporter\.config\.output_dir"\n/);
        expect(text).toMatch(/# {3}"jobs\.nightly"\n/);
    });
});

// The check itself runs after every test of this file: see `untroubled`.
test('no page raised an error, a dialog or a policy violation', async ({ page, console }) => {
    await open(page, console);
    await set(page, 'system-disk replicas', '2');
    await preview(page);
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    await expect(replicas(page)).toHaveValue('2');
});
