// The Jobs of a manifest, which the page has in its YAML and not yet in its form.
import type { Page } from '@playwright/test';
import {
    applyButton, change, changes, download, expect, JOBS, open, press, preview, running, shown,
    test, yaml,
} from './manifest-page';
import type { Console } from './server';

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: JOBS } });

const RIGHT = `jobs:
  download:
    agent: Download
    config:
      url: https://example.com/right
`;

/** Write in the YAML of what is running, and preview it. */
async function write(page: Page, edit: (text: string) => string) {
    await yaml(page).fill(edit(await yaml(page).inputValue()));
    await preview(page);
}

async function apply(page: Page) {
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    await expect(yaml(page)).toBeEditable();
}

async function job(console: Console) {
    const answer = await fetch(`${console.url}/api/workloads/download`);
    return ((await answer.json()) as {
        data: { result: string | null; runs_started: number; spec_version: number };
    }).data;
}

async function openYaml(page: Page, console: Console) {
    await expect.poll(async () => (await job(console)).result).toBe('failed');
    await open(page, console, 'app replicas');
    await press(page, 'YAML');
}

test('a Job of a program is corrected in the YAML and runs again', async ({ page, console }) => {
    await openYaml(page, console);
    // It is the program's: the manifest leaves it out until it names it.
    await expect(yaml(page)).not.toHaveValue(/download/);
    await write(page, text => text + RIGHT);
    await expect(changes(page)).toHaveCount(1);
    await expect(change(page, 'download')).toContainText('managed by the manifest from now on');
    await expect(change(page, 'download')).toContainText('used by the next run');
    await apply(page);
    expect(await job(console)).toMatchObject({ result: 'failed', runs_started: 1 });

    await write(page, text => text.replace('maxAttempts: 1', 'maxAttempts: 3'));
    await expect(change(page, 'download')).toContainText(/maxAttempts\s*from 1 to 3/);
    await apply(page);

    await page.goto(`${console.url}/workloads/download`);
    await press(page, 'Run again');
    await expect.poll(() => job(console)).toMatchObject({ result: 'succeeded', runs_started: 2 });
});

test('the file to keep has the Job once the manifest manages it', async ({ page, console }) => {
    await openYaml(page, console);
    expect(await download(page)).toContain('"jobs.download"');
    await write(page, text => text + RIGHT);
    expect(await download(page)).not.toContain('"jobs.download"');
    await apply(page);
    const file = await download(page);
    expect(file).not.toContain('Not in this file');
    expect(file).toContain('url: https://example.com/right');
});

test('a Job the program changes after the preview refuses the apply', async ({
    page, console,
}) => {
    await openYaml(page, console);
    await write(page, text => text + RIGHT);
    const before = await running(console);
    console.tell('edit');
    await expect.poll(async () => (await job(console)).spec_version).toBe(2);
    // The generation does not count it: the page has nothing to notice.
    expect(await running(console)).toMatchObject({ generation: before.generation });
    await applyButton(page).click();
    await expect(shown(page,
        /Something else created, changed or removed Jobs of your draft \(download\)/).first())
        .toBeVisible();
    expect((await running(console)).yaml).toBe(before.yaml);
    await preview(page);
    await apply(page);
});
