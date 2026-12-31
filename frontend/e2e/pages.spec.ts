// From one page to another: what moves, and where the page is scrolled to.
import type { Page } from '@playwright/test';
import { expect, test } from './server';

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const overview = (page: Page) => page.getByRole('region', { name: 'Runs over time' });
const workload = (page: Page, name: string) =>
    overview(page).getByRole('link').filter({ hasText: name });
const scrolled = (page: Page) => page.evaluate(() => Math.round(scrollY));
const scrollTo = async (page: Page, top: number) => {
    await page.evaluate(to => window.scrollTo(0, to), top);
    // The page is told of it in the next frame.
    await page.evaluate(() => new Promise(done => { requestAnimationFrame(() => setTimeout(done)); }));
};

/** Follow a link of the header without scrolling up to it, as a key does. */
const follow = (page: Page, name: string) => page.getByRole('navigation', { name: 'Pages' })
    .getByRole('link', { name }).evaluate((link: HTMLElement) => link.click());

interface Held { moving: string[]; outEnds: number; inStarts: number }

/** Stop each transition after 100 ms, for it to be looked at. */
async function hold(page: Page) {
    await page.addInitScript(() => {
        const real = document.startViewTransition.bind(document);
        document.startViewTransition = (update: never) => {
            const transition = real(update);
            void transition.ready.then(() => {
                const held = document.getAnimations().filter(item =>
                    (item.effect as KeyframeEffect).pseudoElement?.startsWith('::view-transition'));
                for (const item of held) {
                    item.pause();
                    item.currentTime = 100;
                }
                const parts = held.map(item => item.effect as KeyframeEffect);
                const of = (name: string) =>
                    parts.find(item => item.pseudoElement === `::view-transition-${name}(root)`)!;
                Object.assign(window, {
                    letGo: () => held.forEach(item => item.finish()),
                    held: {
                        moving: parts.map(item => item.pseudoElement),
                        outEnds: of('old').getComputedTiming().endTime,
                        inStarts: of('new').getTiming().delay,
                    },
                });
            });
            return transition;
        };
    });
}

type Holding = Window & { held?: Held; letGo: () => void };
const held = (page: Page) => page.evaluate(() => (window as unknown as Holding).held);
const letGo = (page: Page) => page.evaluate(() => {
    const holding = window as unknown as Holding;
    delete holding.held;
    holding.letGo();
});

/** The moving name as it is, or without one of its two pictures. */
async function nameDrawn(page: Page, without?: 'old' | 'new') {
    const clip = await page.evaluate(hidden => {
        // The CSP refuses a style element. The computed style of a picture that is not
        // drawn cannot be asked for: Chrome does not tell the truth.
        const sheet = document.styleSheets[0]!;
        if (hidden) {
            sheet.insertRule(`::view-transition-${hidden}(workload-name) {
                display: none !important; }`, sheet.cssRules.length);
        }
        const box = getComputedStyle(
            document.documentElement, '::view-transition-group(workload-name)');
        const { e, f } = new DOMMatrix(box.transform);
        return { x: e, y: f, width: parseFloat(box.width), height: parseFloat(box.height) };
    }, without);
    const drawn = (await page.screenshot({ clip })).toString('base64');
    if (without) {
        await page.evaluate(() => {
            const sheet = document.styleSheets[0]!;
            sheet.deleteRule(sheet.cssRules.length - 1);
        });
    }
    return drawn;
}

test('the picture of the title is the one that moves, both ways', async ({ page, console }) => {
    await hold(page);
    await page.goto(console.url);
    await workload(page, 'collector').click();
    for (const { title, idle, moving } of [
        { title: 'collector', idle: 'old', moving: 'new' },
        { title: 'Overview', idle: 'new', moving: 'old' },
    ] as const) {
        await expect.poll(() => held(page)).toBeTruthy();
        await expect(heading(page)).toHaveText(title);
        const drawn = await nameDrawn(page);
        // Not toBe, which would print the pictures.
        expect(await nameDrawn(page, idle) === drawn).toBe(true);
        expect(await nameDrawn(page, moving) === drawn).toBe(false);
        const { moving: parts, outEnds, inStarts } = (await held(page))!;
        expect(parts).toContain('::view-transition-group(workload-name)');
        expect(parts.filter(name => name.includes('header'))).toEqual([]);
        // One page after the other, never the two of them to be read at once.
        expect(outEnds).toBeLessThanOrEqual(inStarts);
        await letGo(page);
        if (title === 'collector') await page.goBack();
    }
});

test.describe('in a low window', () => {
    test.use({ viewport: { width: 1280, height: 420 } });

    test('a page starts from its top, and is found again where it was left', async ({ page, console }) => {
        await page.goto(console.url);
        await expect(workload(page, 'collector')).toBeVisible();
        await scrollTo(page, 150);
        await workload(page, 'collector').evaluate((link: HTMLElement) => link.click());
        await expect(heading(page)).toHaveText('collector');
        await expect.poll(() => scrolled(page)).toBe(0);
        await scrollTo(page, 90);
        await page.goBack();
        await expect(heading(page)).toHaveText('Overview');
        await expect.poll(() => scrolled(page)).toBe(150);
        await page.goForward();
        await expect(heading(page)).toHaveText('collector');
        await expect.poll(() => scrolled(page)).toBe(90);
    });

    test('also one that waits for its data to be as long as it was', async ({ page, console }) => {
        await page.goto(`${console.url}/map`);
        await expect(heading(page)).toHaveText('Map');
        await expect(page.getByText('Orchestrator', { exact: true })).toBeVisible();
        await scrollTo(page, 150);
        await follow(page, 'Agents');
        await expect(heading(page)).toHaveText('Agents');
        // By the next reading, which is without them, the connections are gone.
        await page.waitForResponse(/\/api\/workloads$/);
        await page.waitForResponse(/\/api\/workloads$/);
        await page.goBack();
        await expect.poll(() => scrolled(page)).toBe(150);
    });

    test('whoever scrolls after going back stays there', async ({ page, console }) => {
        await page.goto(console.url);
        await expect(workload(page, 'collector')).toBeVisible();
        await scrollTo(page, 200);
        await follow(page, 'History');
        await expect(heading(page)).toHaveText('History');
        await page.goBack();
        await expect.poll(() => scrolled(page)).toBe(200);
        await page.mouse.move(640, 200);
        await page.mouse.wheel(0, -120);
        await expect.poll(() => scrolled(page)).toBe(80);
        // Longer than the page would be put back for.
        await page.waitForTimeout(1200);
        expect(await scrolled(page)).toBe(80);
    });
});
