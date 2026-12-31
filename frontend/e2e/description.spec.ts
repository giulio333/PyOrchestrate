// What a workload is for: written in the manifest page, read on the page of the workload.
import {
    applyButton, DEPENDENT, expect, expectYaml, open, preview, shown, test,
} from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({ options: { server: ['--allow-control'], program: DEPENDENT } });

const TEXT = 'Answers the orders of the shop.';

test('a description is written in the form, and read on the page', async ({ page, console }) => {
    const attempts = async () => {
        const answer = await fetch(`${console.url}/api/workloads/db`);
        return ((await answer.json()) as { data: { attempts_started: number } }).data.attempts_started;
    };
    await page.goto(`${console.url}/workloads/db`);
    await expect(page.getByRole('heading', { level: 1, name: 'db' })).toBeVisible();
    await expect(page.getByText(TEXT)).toHaveCount(0);

    await open(page, console, 'db replicas');
    const field = page.getByRole('textbox', { name: 'db description', exact: true });
    await expect(field).toHaveValue('');
    await field.fill(TEXT);
    await field.press('Enter');
    await expectYaml(page, new RegExp(`description: ${TEXT}`));
    await preview(page);
    await expect(shown(page, 'description').last()).toBeVisible();
    await applyButton(page).click();
    await expect(shown(page, /^Applied\b/).first()).toBeVisible();

    await page.goto(`${console.url}/workloads/db`);
    await expect(page.getByRole('main').getByText(TEXT)).toBeVisible();
    // The replica that was running still is.
    expect(await attempts()).toBe(1);

    await open(page, console, 'db replicas');
    await field.fill('');
    await field.press('Enter');
    await expectYaml(page, /description/, false);
});
