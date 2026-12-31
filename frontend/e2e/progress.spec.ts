import { expect, test } from './server';

test.use({ options: { extras: ['halfway'] } });

test('a Job that reports how far it got shows it in the list and on its page',
    async ({ page, console }) => {
        await page.goto(console.url);

        const row = page.locator('[data-workload="backup"]');
        await expect(row).toContainText('63%');
        await row.getByRole('link').click();

        await expect(page.getByTestId('fact')).toHaveText('Running, 63%');
        await expect(page.getByRole('progressbar', { name: 'Progress' }))
            .toHaveAttribute('aria-valuenow', '63');
    });
