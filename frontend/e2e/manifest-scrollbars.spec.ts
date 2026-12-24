// With scrollbars that take room, as on a computer with a mouse. A press on one may
// never be told to have ended, and must not stop the page from being drawn.
import { EXAMPLE, expect, open, replicas, scale, test } from './manifest-page';

test.describe.configure({ timeout: 60_000 });
test.use({
    options: { server: ['--allow-control'], program: EXAMPLE },
    // A browser without a screen hides them.
    launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] },
    // Low, for the column on the right to have one of its own.
    viewport: { width: 1000, height: 300 },
});

test('a press on a scrollbar holds nothing', async ({ page, console }) => {
    await open(page, console);
    const bars = await page.evaluate(() => {
        const { clientWidth } = document.documentElement;
        const aside = document.querySelector('aside')!;
        const { right, top } = aside.getBoundingClientRect();
        return [
            { x: (clientWidth + innerWidth) / 2, y: 100, wide: innerWidth - clientWidth },
            { x: right - 4, y: top + 60, wide: aside.offsetWidth - aside.clientWidth },
        ];
    });
    let count = 1;
    for (const { x, y, wide } of bars) {
        expect(wide).toBeGreaterThan(8);
        await page.mouse.move(x, y);
        await page.mouse.down();
        await scale(console, count += 1);
        await expect(replicas(page)).toHaveValue(String(count));
        await page.mouse.up();
    }
});
