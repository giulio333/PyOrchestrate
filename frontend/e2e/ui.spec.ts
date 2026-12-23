// The components in a page that only the development server serves.
import { fileURLToPath } from 'node:url';
import { type Page, expect, test as base } from '@playwright/test';
import { createServer, type ViteDevServer } from 'vite';

const FRONTEND = fileURLToPath(new URL('..', import.meta.url));
const NAMES = ['Timeline', 'Header', 'Headline', 'Notice', 'WorkloadRow', 'ReplicaRing',
    'JobMark', 'Chip', 'Digits', 'Slots', 'Stepper', 'EventList', 'Choice', 'Button',
    'Field', 'ChangeRow', 'TimelineExtremes'];

const test = base.extend<object, { gallery: string }>({
    // Playwright wants the fixtures named by a pattern, also when there are none.
    // oxlint-disable-next-line no-empty-pattern
    gallery: [async ({}, use, worker) => {
        const server: ViteDevServer = await createServer({
            root: FRONTEND,
            logLevel: 'error',
            cacheDir: `node_modules/.vite-gallery-${worker.workerIndex}`,
            server: { host: '127.0.0.1', port: 0 },
            // Found late, a dependency would reload the page in the middle of a test.
            optimizeDeps: {
                include: ['react', 'react-dom/client', 'react/jsx-dev-runtime', 'react-router'],
            },
        });
        try {
            await server.listen();
            await use(`${server.resolvedUrls!.local[0]}e2e/gallery/index.html`);
        } finally {
            await server.close();
        }
    }, { scope: 'worker' }],
});

// The times of the mockup.
test.use({ timezoneId: 'Europe/Rome' });

const timeline = (page: Page) =>
    page.getByTestId('component-Timeline').getByRole('region', { name: 'Runs over time' });
const line = (page: Page, name: string) => timeline(page).getByRole('button', { name });
const animations = (page: Page) => page.evaluate(() => document.getAnimations().length);
const press = (page: Page, name: string) =>
    page.getByRole('button', { name, exact: true }).click();
const shift = (page: Page) =>
    timeline(page).evaluate(el => Number(el.style.getPropertyValue('--shift')));
const settled = (page: Page) => expect(timeline(page)).toHaveAttribute('data-settled');
const frames = (page: Page, count = 5) => page.evaluate(async left => {
    while (left--) await new Promise(requestAnimationFrame);
}, count);

async function open(page: Page, url: string): Promise<string[]> {
    const found: string[] = [];
    page.on('console', message => {
        if (['error', 'warning'].includes(message.type())) found.push(message.text());
    });
    page.on('pageerror', error => found.push(String(error)));
    await page.goto(url);
    await expect(timeline(page)).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    return found;
}

/** The text of the page whose contrast with what is behind it is too low. */
function faint(page: Page) {
    return page.evaluate(() => {
        const rgb = (value: string) => value.match(/[\d.]+/g)!.map(Number);
        const light = (value: number[]) => value.slice(0, 3).map(channel => channel / 255)
            .map(c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
            .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i]!, 0);
        const behind = (element: Element | null): number[] => {
            for (; element; element = element.parentElement) {
                const colour = rgb(getComputedStyle(element).backgroundColor);
                if ((colour[3] ?? 1) > 0) return colour;
            }
            return rgb(getComputedStyle(document.body).backgroundColor);
        };
        const low: string[] = [];
        let checked = 0;
        for (const element of document.body.querySelectorAll('*')) {
            const field = element instanceof HTMLInputElement;
            const own = [...element.childNodes].some(node =>
                node.nodeType === Node.TEXT_NODE && node.textContent!.trim());
            if (!own && !field) continue;
            // WCAG asks nothing of what cannot be used or seen.
            if (element.closest(':disabled, [inert]')) continue;
            if (!element.checkVisibility({ opacityProperty: true })) continue;
            const pseudo = field && !element.value ? '::placeholder' : null;
            const [a, b] = [light(rgb(getComputedStyle(element, pseudo).color)),
                light(behind(element))].sort((x, y) => y - x);
            checked += 1;
            const ratio = (a! + 0.05) / (b! + 0.05);
            if (ratio < 4.5) low.push(`${ratio.toFixed(2)} ${element.textContent!.slice(0, 40)}`);
        }
        return { low, checked };
    });
}

for (const theme of ['light', 'dark'] as const) {
    test(`every component is drawn, and reads, in the ${theme} theme`, async (
        { page, gallery }, info,
    ) => {
        await page.emulateMedia({ colorScheme: theme });
        const found = await open(page, gallery);
        for (const name of NAMES) {
            const shot = await page.getByTestId(`component-${name}`)
                .screenshot({ path: info.outputPath(`${name}-${theme}.png`) });
            expect(shot.length).toBeGreaterThan(0);
        }
        const { low, checked } = await faint(page);
        expect(checked).toBeGreaterThan(80);
        expect(low).toEqual([]);
        expect(found).toEqual([]);
    });
}

test('a number that rolls says its value', async ({ page, gallery }) => {
    await open(page, gallery);
    const count = page.getByTestId('count');
    await expect(count).toMatchAriaSnapshot('- text: "12"');
    expect(await count.ariaSnapshot()).not.toContain('0123456789');
    await press(page, 'Count down');
    await expect(count).toMatchAriaSnapshot('- text: "9"');
});

test('every line is a button named after its run', async ({ page, gallery }) => {
    await open(page, gallery);
    const lines = timeline(page).getByRole('button');
    await expect(lines).toHaveCount(12);
    await expect(line(page, 'collector, revision 5, running since 14:07')).toHaveCount(3);
    await expect(line(page, 'cleanup, failed at 14:09, boom')).toHaveCount(1);
    await expect(line(page, 'nightly-report, done at 14:05')).toHaveCount(1);
});

test('a line is read by pointer, and each row is one stop of Tab', async ({ page, gallery }) => {
    await open(page, gallery);
    const read = page.getByTestId('read');
    const newest = line(page, 'publisher, revision 1, running since 14:04');
    // A line that glides is never still enough for Playwright.
    await newest.hover({ position: { x: 5, y: 10 }, force: true });
    await expect(read).toHaveText(/publisher-2/);
    await page.mouse.move(0, 0);
    await expect(read).toHaveText('none');
    await newest.focus();
    await expect(read).toHaveText(/publisher-2/);
    await expect(newest).toHaveCSS('outline-style', 'solid');
    await page.keyboard.press('ArrowLeft');
    await expect(read).toHaveText(/publisher-1/);
    await page.keyboard.press('Tab');
    await expect(read).toHaveText(/notifier-1/);
    await page.keyboard.press('Shift+Tab');
    await expect(read).toHaveText(/publisher-2/);
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.press('ArrowRight');
    await expect(read).toHaveText(/publisher-2/);
    await page.getByRole('button', { name: 'New reading' }).focus();
    await expect(read).toHaveText('none');
});

test('a short run can still be pointed at, cross included', async ({ page, gallery }) => {
    await open(page, gallery);
    const short = page.getByTestId('component-TimelineExtremes').getByRole('button');
    await short.scrollIntoViewIfNeeded();
    const box = (await short.boundingBox())!;
    expect(box.width).toBeLessThan(4);
    const hit = await short.evaluate((button, { x, y }) => [-5, 0, 5]
        .every(dx => document.elementFromPoint(x + dx, y) === button),
    { x: box.x + box.width / 2, y: box.y + box.height / 2 });
    expect(hit).toBe(true);
});

test('time passes between readings without drawing again', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const running = line(page, 'publisher, revision 1, running since 14:04');
    const renders = page.getByTestId('renders');
    const before = { x: (await running.boundingBox())!.x, shift: await shift(page),
        renders: await renders.textContent() };
    await page.waitForTimeout(500);
    expect(await shift(page)).toBeGreaterThan(before.shift);
    expect((await running.boundingBox())!.x).toBeLessThan(before.x);
    expect(await renders.textContent()).toBe(before.renders);
});

test('nothing moves on the first load, then only what is new', async ({ page, gallery }) => {
    await open(page, gallery);
    expect(await animations(page)).toBe(0);
    await settled(page);
    expect(await animations(page)).toBe(0);
    await press(page, 'Start a replica');
    // Its row grows and its dot pops; no line that was there is touched.
    const moving = await page.evaluate(() => document.getAnimations()
        .map(animation => (animation as CSSTransition).transitionProperty));
    expect(moving).toContain('height');
    expect(moving).not.toContain('left');
    expect(moving).not.toContain('width');
});

test('with reduced motion nothing moves at all', async ({ page, gallery }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await open(page, gallery);
    expect(await animations(page)).toBe(0);
    for (const name of ['Start a replica', 'Fail a replica', '1 h', 'Remove cleanup',
        'Count down', 'Add an event']) {
        await press(page, name);
        expect(await animations(page), name).toBe(0);
    }
    await expect(timeline(page).getByText('cleanup', { exact: true })).toHaveCount(0);
    const before = await shift(page);
    await page.waitForTimeout(500);
    expect(await shift(page)).toBe(before);
});

test('a row that is gone closes before it leaves', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const name = timeline(page).getByText('cleanup', { exact: true });
    await press(page, 'Remove cleanup');
    await expect(name).toHaveCount(1);
    expect(await animations(page)).toBeGreaterThan(0);
    await expect(name).toHaveCount(0);
});

/** Where the right end of the line is on screen, at each of the next frames. */
function follow(page: Page, name: string, milliseconds: number) {
    return line(page, name).evaluate(async (button, length) => {
        const found: number[] = [];
        const end = performance.now() + length;
        while (performance.now() < end) {
            await new Promise(requestAnimationFrame);
            // Read at the next task: what this frame draws, the glide included.
            await new Promise(resolve => setTimeout(resolve));
            found.push(button.getBoundingClientRect().right);
        }
        return found;
    }, milliseconds);
}

const steps = (found: number[]) => found.slice(1).map((value, i) => value - found[i]!);
const ENDED = 'nightly-report, done at 14:05';

test('a reading moves no line by a step', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const sampling = follow(page, ENDED, 900);
    for (let i = 0; i < 3; i += 1) {
        await page.waitForTimeout(200);
        await press(page, 'New reading');
    }
    expect(Math.max(...steps(await sampling).map(Math.abs))).toBeLessThan(0.6);
});

for (const interrupted of [false, true]) {
    test(`another range slides the lines, ${interrupted ? 'also through' : 'with no'} a reading`,
        async ({ page, gallery }) => {
            await open(page, gallery);
            await settled(page);
            const sampling = follow(page, ENDED, 1200);
            await page.waitForTimeout(150);
            await press(page, '1 h');
            if (interrupted) {
                await page.waitForTimeout(60);
                await press(page, 'New reading');
            }
            const found = await sampling;
            const travel = found.at(-1)! - found[0]!;
            expect(travel).toBeGreaterThan(100);
            const moves = steps(found);
            // Always the same way, and never most of the way at once.
            expect(Math.min(...moves)).toBeGreaterThan(-0.6);
            expect(Math.max(...moves)).toBeLessThan(travel * 0.4);
            expect(moves.filter(move => move > 1).length).toBeGreaterThan(6);
        });
}

test('a run that a shorter range leaves out slides away first', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const old = line(page, 'publisher, revision 1, failed at 13:40, boom');
    await expect(old).toHaveCount(0);
    await press(page, '1 h');
    await expect(old).toHaveCount(1);
    await expect(timeline(page)).not.toHaveAttribute('data-sliding');
    await press(page, '15 min');
    const found = await follow(page, 'publisher, revision 1, failed at 13:40, boom', 150);
    expect(found.at(-1)!).toBeLessThan(found[0]! - 20);
    await expect(old).toHaveCount(0);
});

test('a new workload opens without a jump', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    await press(page, 'Add a workload');
    const moving = await page.evaluate(() => document.getAnimations()
        .map(animation => (animation as CSSTransition).transitionProperty));
    expect(moving).toContain('margin-bottom');
});

test('a lost orchestrator stops the time', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    await press(page, 'Toggle live');
    const before = await shift(page);
    await page.waitForTimeout(500);
    expect(await shift(page)).toBe(before);
});

test('back from a hidden tab the present is there, without moving', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const hide = (hidden: boolean) => page.evaluate(value => {
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
        document.dispatchEvent(new Event('visibilitychange'));
    }, hidden);
    await hide(true);
    await expect(timeline(page)).not.toHaveAttribute('data-settled');
    const still = await shift(page);
    await page.waitForTimeout(500);
    expect(await shift(page)).toBe(still);
    await hide(false);
    await frames(page, 2);
    expect(await shift(page)).toBeGreaterThan(still);
    await expect(timeline(page)).not.toHaveAttribute('data-settled');
    // The first reading after the return lands at once.
    await page.getByRole('button', { name: 'Start a replica' }).evaluate(
        button => (button as HTMLButtonElement).click());
    expect(await animations(page)).toBe(0);
    await settled(page);
});

test('nothing widens a narrow page, and dated ranges stay legible', async ({ page, gallery }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await open(page, gallery);
    const wide = () => page.evaluate(() =>
        document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(await wide()).toBe(0);
    for (const range of ['15 min', '24 h']) {
        await press(page, range);
        await page.waitForTimeout(500);
        const boxes = await timeline(page).locator('[data-axis] *').evaluateAll(items => items
            .filter(item => !item.firstElementChild && item.textContent
                && item.checkVisibility({ opacityProperty: true })
                && Number(getComputedStyle(item).opacity) > 0.05)
            .map(item => item.getBoundingClientRect())
            .map(({ left, right }) => ({ left, right }))
            .sort((a, b) => a.left - b.left));
        expect(boxes.length).toBeGreaterThan(2);
        boxes.slice(1).forEach((box, i) => expect(box.left).toBeGreaterThan(boxes[i]!.right));
    }
});

test('the mark can be touched', async ({ page, gallery }) => {
    await open(page, gallery);
    const mark = page.getByRole('link', { name: 'PyOrchestrate, overview' }).first();
    const box = (await mark.boundingBox())!;
    expect(box.width).toBeGreaterThanOrEqual(44);
    expect(box.height).toBeGreaterThanOrEqual(44);
});
