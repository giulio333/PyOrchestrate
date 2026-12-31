// The Jobs of the manifest page: those of a manifest, and those that only a program has.
import type { Locator, Page } from '@playwright/test';
import {
    applyButton, change, changes, discardButton, download, expect, expectYaml, field, JOBS,
    JOBS_FILE, line, open, press, preview, previewButton, running, set, shown, test, together, yaml,
    openAdder,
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
    // Until the new state is read the button says so, and the text is still the draft.
    await expect(previewButton(page)).toBeVisible();
    await expect(discardButton(page)).toBeHidden();
}

async function job(console: Console, name = 'download') {
    const answer = await fetch(`${console.url}/api/workloads/${name}`);
    return ((await answer.json()) as {
        data: { result: string | null; runs_started: number; spec_version: number };
    }).data;
}

const RIGHT_URL = 'https://example.com/right';
const jobs = (page: Page) => page.getByRole('region', { name: 'Jobs', exact: true });
const title = (page: Page, name: string) =>
    jobs(page).getByRole('heading', { name, exact: true });
const start = (page: Page, name: string, option: string) =>
    page.getByRole('group', { name: `${name} start`, exact: true })
        .getByRole('button', { name: option, exact: true });

/** The form, once `download` has failed. */
async function openForm(page: Page, console: Console, first = 'Worker slots') {
    await expect.poll(async () => (await job(console)).result).toBe('failed');
    await open(page, console, first);
}

/** Takes over a Job of the program. */
async function edit(page: Page, name: string) {
    await press(page, `Manage Job ${name} here`);
    await expect(field(page, `${name} attempts`)).toBeVisible();
}

const settings = (page: Page) => page.getByRole('region', { name: 'Settings' });
const CHANGED = 'Settings changed since this run';

async function runAgain(page: Page, console: Console, name = 'download') {
    await page.goto(`${console.url}/workloads/${name}`);
    await expect(settings(page)).toContainText(RIGHT_URL);
    // One that never ran has no run to compare with.
    await expect(shown(page, CHANGED)).toHaveCount(name === 'export' ? 0 : 1);
    await press(page, /^Run( again)?$/);
    await expect.poll(async () => (await job(console, name)).result).toBe('succeeded');
    await expect(shown(page, 'Done').first()).toBeVisible();
    await expect(shown(page, CHANGED)).toHaveCount(0);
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
    expect(file).not.toContain('"jobs.download"');
    expect(file).toContain('"jobs.export"');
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

test.describe('a Job of the manifest', () => {
    test.use({ options: { server: ['--allow-control'], program: JOBS_FILE } });

    test('is corrected in the form and runs again', async ({ page, console }) => {
        await openForm(page, console, 'download url');
        await expect(jobs(page)).toContainText('Failed');
        await set(page, 'download url', RIGHT_URL);
        await expect(jobs(page)).toContainText('Was https://example.com/wrong');
        await preview(page);
        await expect(change(page, 'download')).toContainText('used by the next run');
        await expect(change(page, 'download'))
            .toContainText(/url\s*from https:\/\/example.com\/wrong to https:\/\/example.com\/right/);
        // The name leads to the Job.
        await change(page, 'download').getByRole('button', { name: 'download' }).click();
        await expect(title(page, 'download')).toBeFocused();
        await apply(page);
        expect(await job(console)).toMatchObject({ result: 'failed', runs_started: 1 });
        await runAgain(page, console);
    });

    test('has a start and its attempts, back to the default when emptied', async ({
        page, console,
    }) => {
        await openForm(page, console, 'download url');
        await expect(start(page, 'download', 'Automatic')).toHaveAttribute('aria-pressed', 'true');
        await start(page, 'download', 'Manual').click();
        await expect(start(page, 'download', 'Manual')).toHaveAttribute('aria-pressed', 'true');
        await expect(jobs(page)).toContainText('Was Automatic');
        await set(page, 'download attempts', '3');
        await expect(jobs(page)).toContainText('Was 1');
        await preview(page);
        await expect(change(page, 'download')).toContainText(/maxAttempts\s*from 1 to 3/);
        await expect(change(page, 'download')).toContainText(/start\s*from auto to manual/);
        await set(page, 'download attempts', '');
        await expect(field(page, 'download attempts')).toHaveValue('1');
        await start(page, 'download', 'Automatic').click();
        await expect(discardButton(page)).toBeHidden();
        await set(page, 'download attempts', 'many');
        await previewButton(page).click();
        await expect(shown(page, /maxAttempts/).first()).toBeVisible();
    });

    test('removed is not one of the program', async ({ page, console }) => {
        await openForm(page, console, 'download url');
        await openAdder(page, 'Add Job');
        await field(page, 'New Job name').fill('more');
        await press(page, 'Add Job');
        await press(page, 'Remove Job download');
        await expect(title(page, 'download')).toHaveCount(0);
        await expect(page.getByRole('button', { name: 'Manage Job download here' })).toHaveCount(0);
        await expect(title(page, 'Jobs')).toBeFocused();
        await preview(page);
        await expect(change(page, 'download')).toContainText('Removed');
        // Its name can be used again.
        await openAdder(page, 'Add Job');
        await field(page, 'New Job name').fill('download');
        await press(page, 'Add Job');
        await expect(title(page, 'download')).toBeVisible();
    });
});

test.describe('a Job slow to stop', () => {
    test.use({ options: { server: ['--allow-control'], program: JOBS_FILE } });

    test('removed, is not told as one of the program meanwhile', async ({ page, console }) => {
        await openForm(page, console, 'download url');
        await openAdder(page, 'Add Job');
        await field(page, 'New Job name').fill('slow');
        await page.getByLabel('New Job agent').selectOption('Slow');
        await press(page, 'Add Job');
        await preview(page);
        await apply(page);
        await expect(jobs(page)).toContainText('Running');
        await press(page, 'Remove Job slow');
        await preview(page);
        await expect(change(page, 'slow')).toContainText('stops the current run');
        await page.getByRole('checkbox', { name: 'Remove 1 resource' }).check();
        await apply(page);
        // It is still there, for the orchestrator.
        expect((await fetch(`${console.url}/api/workloads/slow`)).status).toBe(200);
        await expect(page.getByRole('button', { name: 'Manage Job slow here' })).toHaveCount(0);
        expect(await download(page)).not.toContain('slow');
        expect((await fetch(`${console.url}/api/workloads/slow`)).status).toBe(200);
    });
});

test('a Job of a program is corrected in the form and runs again', async ({ page, console }) => {
    await openForm(page, console);
    await together(page, /^download/, /Failed/, /Manage here/);
    await together(page, /^export/, /Never run/, /Manage here/);
    await edit(page, 'download');
    await expect(title(page, 'download')).toBeFocused();
    await expect(field(page, 'download url')).toHaveValue('https://example.com/wrong');
    await expect(discardButton(page)).toBeVisible();
    await set(page, 'download url', RIGHT_URL);
    await expect(jobs(page)).toContainText('Was https://example.com/wrong');
    await preview(page);
    await expect(change(page, 'download')).toContainText('managed by the manifest from now on');
    await expect(change(page, 'download')).toContainText(/url\s*from \S+wrong to \S+right/);
    await apply(page);
    expect(await job(console)).toMatchObject({ result: 'failed', runs_started: 1 });
    await expect(title(page, 'download')).toBeVisible();
    await runAgain(page, console);
});

test('taken over with the keyboard, the program keeps what only it can set', async ({
    page, console,
}) => {
    await openForm(page, console);
    await page.getByRole('button', { name: 'Manage Job export here' }).focus();
    await page.keyboard.press('Enter');
    await expect(title(page, 'export')).toBeFocused();
    await together(page, /folder/, /\/data/, /set in code/i);
    await expect(start(page, 'export', 'Manual')).toHaveAttribute('aria-pressed', 'true');
    await expect(field(page, 'export attempts')).toHaveValue('2');
    await start(page, 'export', 'Automatic').focus();
    await page.keyboard.press('Space');
    await expect(start(page, 'export', 'Automatic')).toHaveAttribute('aria-pressed', 'true');
    await expect(start(page, 'export', 'Automatic')).toBeFocused();
    await expectYaml(page, /start: auto/);
});

test('a Job without its ConfigMap gets a value instead', async ({ page, console }) => {
    await openForm(page, console);
    await edit(page, 'export');
    await expect(field(page, 'export url')).toHaveValue('site.url');
    await expect(jobs(page)).toContainText('No longer there');
    await press(page, 'Use a value for export url');
    await expect(field(page, 'export url')).toBeFocused();
    await set(page, 'export url', RIGHT_URL);
    await expect(jobs(page)).toContainText('Was site.url');
    await preview(page);
    await apply(page);
    await runAgain(page, console, 'export');
});

test('a Job is added, and starts or waits', async ({ page, console }) => {
    await openForm(page, console);
    for (const [name, kind] of [['app', 'Job'], ['download', 'Job'], ['export', 'Deployment']]) {
        await openAdder(page, `Add ${kind}`);
        await field(page, `New ${kind} name`).fill(name!);
        await press(page, `Add ${kind}`);
        await expect(shown(page, `${name} already exists`)).toBeVisible();
        await field(page, `New ${kind} name`).fill('');
    }
    for (const name of ['now', 'later']) {
        await openAdder(page, 'Add Job');
        await field(page, 'New Job name').fill(name);
        await page.getByLabel('New Job agent').selectOption('Download');
        await press(page, 'Add Job');
        await set(page, `${name} url`, RIGHT_URL);
    }
    await start(page, 'later', 'Manual').click();
    await preview(page);
    await expect(change(page, 'now')).toContainText('starts now');
    await expect(change(page, 'later')).toContainText('waits to be run');
    await apply(page);
    await expect.poll(async () => (await job(console, 'now')).result).toBe('succeeded');
    await expect(jobs(page)).toContainText('Done');
    expect(await job(console, 'later')).toMatchObject({ runs_started: 0 });
});

test('a start that is no choice of the form is shown as none, and can be corrected', async ({
    page, console,
}) => {
    await openYaml(page, console);
    await yaml(page).fill(`${await yaml(page).inputValue()}${RIGHT}    start: later\n`);
    await press(page, 'Form');
    await line(page, 'download', 'Jobs').click();
    await expect(field(page, 'download attempts')).toBeVisible();
    for (const option of ['Automatic', 'Manual']) {
        await expect(start(page, 'download', option)).toHaveAttribute('aria-pressed', 'false');
    }
    await start(page, 'download', 'Manual').click();
    await expect(start(page, 'download', 'Manual')).toHaveAttribute('aria-pressed', 'true');
    await expectYaml(page, /start: manual/);
});

test('a Job is left to the program again before anything is applied', async ({
    page, console,
}) => {
    await openForm(page, console);
    await edit(page, 'download');
    // It stays, though nothing of it was changed.
    await preview(page);
    await expect(changes(page)).toHaveCount(1);
    await expect(change(page, 'download')).toContainText('managed by the manifest from now on');
    await press(page, 'Remove Job download');
    await expect(page.getByRole('button', { name: 'Manage Job download here' })).toBeVisible();
    await expect(discardButton(page)).toBeHidden();
});

test('only the button of a Job of the program takes it over, not its line', async ({
    page, console,
}) => {
    await openForm(page, console);
    const job = jobs(page).getByRole('group', { name: 'download', exact: true });
    await job.getByText('download', { exact: true }).click();
    await job.getByText('Failed', { exact: true }).click();
    // A click that takes one over has it in the draft by then.
    await edit(page, 'export');
    await expect(title(page, 'export')).toBeVisible();
    await expect(title(page, 'download')).toHaveCount(0);
});

test('an Edit without an answer says why beside its button', async ({ page, console }) => {
    await openForm(page, console);
    await page.route('**/api/manifest?job=*', route =>
        route.fulfill({ status: 503, json: { detail: 'No answer within 5 s' } }));
    await press(page, 'Manage Job download here');
    await together(page, /^download/, /No answer within 5 s/, /Manage here/);
    await expect(discardButton(page)).toBeHidden();
    await page.unroute('**/api/manifest?job=*');
    await edit(page, 'download');
    await expect(shown(page, 'No answer within 5 s')).toHaveCount(0);
});

test('the values of before are those of now, when the program changes the Job', async ({
    page, console,
}) => {
    await openForm(page, console);
    await edit(page, 'download');
    console.tell('edit');
    await expect.poll(async () => (await job(console)).spec_version).toBe(2);
    await preview(page);
    await expect(change(page, 'download')).toContainText(/maxAttempts\s*from 2 to 1/);
    await expect(jobs(page)).toContainText('Was 2');
});

test('the page of a Job of a program has its settings', async ({ page, console }) => {
    await page.goto(`${console.url}/workloads/export`);
    await expect(settings(page).locator('dt')).toHaveText(['Agent', 'url', 'folder']);
    await expect(settings(page).locator('dd')).toHaveText(['Download', 'Not found site', '"/data"']);
    await settings(page).getByRole('link', { name: 'Edit in the manifest' }).click();
    await expect(page).toHaveURL(`${console.url}/manifest`);
});

test('that the settings changed is said beside why the run failed', async ({ page, console }) => {
    await page.route('**/api/manifest?job=*', route =>
        route.fulfill({ status: 501, json: { detail: 'no manifest extra' } }));
    await page.goto(`${console.url}/workloads/download`);
    await expect(page.getByTestId('note')).toContainText('404 Not Found');
    await expect(shown(page, CHANGED)).toHaveCount(0);
    console.tell('edit');
    // Also where the settings themselves cannot be read.
    await expect(shown(page, CHANGED)).toBeVisible();
    await expect(settings(page)).toHaveCount(0);
    await expect(page.getByTestId('note')).toContainText('404 Not Found');
});

test.describe('on a phone', () => {
    test.use({ viewport: { width: 375, height: 812 } });

    test('nothing of a Job is wider than the page', async ({ page, console }) => {
        await openForm(page, console);
        await edit(page, 'export');
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
        // What sticks out on the left makes nothing wider.
        const left = async (of: Locator) => (await of.boundingBox())!.x;
        expect(await left(start(page, 'export', 'Automatic')))
            .toBeCloseTo(await left(field(page, 'export attempts')), 0);
    });
});
