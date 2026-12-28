// What a workload depends on: told where it waits, and edited in the manifest page.
import type { Page } from '@playwright/test';
import {
    applyButton, DEPENDENT, expect, expectYaml, open, press, preview, previewButton, shown, test,
} from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: DEPENDENT } });

const note = (page: Page) => page.getByTestId('note');
const box = (page: Page, name: string) =>
    page.getByRole('group', { name: `${name} depends on`, exact: true });
const choice = (page: Page, name: string, on: string) =>
    box(page, name).getByRole('checkbox', { name: on, exact: true });

test('a Deployment says what it waits for, and starts once it is there', async ({ page, console }) => {
    await page.goto(console.url);
    await expect(note(page)).toHaveText('api is waiting for migrate');
    await expect(shown(page, 'Waiting for migrate').first()).toBeVisible();

    await page.goto(`${console.url}/workloads/api`);
    await expect(note(page)).toHaveText('Waiting: migrate has not been run');

    await page.goto(`${console.url}/workloads/migrate`);
    await press(page, /^Run$/);
    await page.goto(`${console.url}/workloads/api`);
    await expect(note(page)).toHaveText('Revision 1');
});

test('dependencies are chosen in the form', async ({ page, console }) => {
    await open(page, console, 'api replicas');
    await box(page, 'api').locator('summary').click();
    await expect(choice(page, 'api', 'migrate')).toBeChecked();

    await choice(page, 'api', 'db').check();
    await choice(page, 'api', 'migrate').uncheck();
    await expect(box(page, 'api')).toContainText('Was migrate');

    await expectYaml(page, /dependsOn: \[db\]|dependsOn:\s+- db\n/);
    await preview(page);
    await expect(page.getByText('dependsOn').last()).toBeVisible();
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();
    // Nothing waits for the Job any more.
    await expect.poll(async () => {
        const answer = await fetch(`${console.url}/api/workloads/api`);
        return ((await answer.json()) as { data: { ready: number } }).data.ready;
    }).toBe(1);
});

test('a cycle is refused by the preview, which shows it', async ({ page, console }) => {
    await open(page, console, 'api replicas');
    await box(page, 'migrate').locator('summary').click();
    await choice(page, 'migrate', 'api').check();
    await previewButton(page).click();
    await expect(shown(page, /forms a cycle: api -> migrate -> api/).first()).toBeVisible();
    await choice(page, 'migrate', 'api').uncheck();
    await expect(shown(page, /forms a cycle/)).toHaveCount(0);
});

test('removing a workload leaves nobody waiting for it', async ({ page, console }) => {
    await open(page, console, 'api replicas');
    await press(page, 'Remove Job migrate');
    await expect(shown(page, /unknown workload/)).toHaveCount(0);
    await expectYaml(page, /dependsOn/, false);
});
