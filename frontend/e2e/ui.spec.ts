// The components in a page that only the development server serves.
import { fileURLToPath } from 'node:url';
import { type Page, expect, test as base } from '@playwright/test';
import { createServer, type ViteDevServer } from 'vite';

const FRONTEND = fileURLToPath(new URL('..', import.meta.url));
const NAMES = ['Timeline', 'Header', 'Headline', 'Notice', 'WorkloadRow', 'ReplicaRing',
    'JobMark', 'Chip', 'Digits', 'Slots', 'Stepper', 'EventList', 'Choice', 'Button',
    'Field', 'Select', 'Check', 'Explained', 'Fact', 'ChangeRow', 'TimelineExtremes', 'Folding'];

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
                include: ['react', 'react-dom/client', 'react/jsx-dev-runtime', 'react-router',
                    '@tanstack/react-query'],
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
            if (element.closest(':disabled, [aria-disabled="true"], [inert]')) continue;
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
    // With reduced motion `--shift` is 0 with or without a loop: count the frames.
    await page.addInitScript(() => {
        const ask = window.requestAnimationFrame.bind(window);
        const counting = window as unknown as { asked: number };
        counting.asked = 0;
        window.requestAnimationFrame = callback => {
            counting.asked += 1;
            return ask(callback);
        };
    });
    await open(page, gallery);
    expect(await animations(page)).toBe(0);
    for (const name of ['Start a replica', 'Fail a replica', '1 h', 'Remove cleanup',
        'Count down', 'Add an event']) {
        await press(page, name);
        expect(await animations(page), name).toBe(0);
    }
    await expect(timeline(page).getByText('cleanup', { exact: true })).toHaveCount(0);
    const asked = () => page.evaluate(() => (window as unknown as { asked: number }).asked);
    await page.waitForTimeout(500);
    expect(await asked()).toBe(0);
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

/**
 * What a frame shows, when it began and when it was read: on a slow machine the
 * frames are far apart, and what is drawn is of a time between the two.
 */
interface Sample { from: number; at: number; x: number }

/**
 * Where the right end of the line is on screen, at each of the next frames: for
 * the given time or, with 'arrival', until it has moved away and come to rest.
 */
function follow(page: Page, name: string, length: number | 'arrival') {
    return line(page, name).evaluate(async (button, length) => {
        const found: { from: number; at: number; x: number }[] = [];
        const section = button.closest('section')!;
        const arrived = () => {
            const [first, last] = [found[0]!.x, found.at(-1)!.x];
            const rests = found.slice(-5).every(item => Math.abs(item.x - last) < 0.5);
            const slid = !section.hasAttribute('data-sliding');
            return !button.isConnected || (Math.abs(last - first) > 20 && rests && slid);
        };
        // A line that never gets there ends the sampling all the same.
        const end = performance.now() + (length === 'arrival' ? 10_000 : length);
        do {
            const from = await new Promise<number>(requestAnimationFrame);
            // Read at the next task: what this frame draws, the glide included.
            await new Promise(resolve => setTimeout(resolve));
            if (!button.isConnected) break;
            const x = button.getBoundingClientRect().right;
            found.push({ from, at: performance.now(), x });
        } while (performance.now() < end && !(length === 'arrival' && arrived()));
        return found;
    }, length);
}

/**
 * Each move from a frame to the next, with the most time the two can be apart:
 * what is read may be of the frame before the one that was asked for.
 */
const steps = (found: Sample[]) => found.slice(1).map((sample, i) => ({
    by: sample.x - found[i]!.x,
    elapsed: sample.at - found[Math.max(0, i - 1)]!.from,
}));
const between = (found: Sample[]) => {
    const [first, last] = [found[0]!.x, found.at(-1)!.x];
    const [low, high] = [Math.min(first, last) + 1, Math.max(first, last) - 1];
    return found.filter(({ x }) => x > low && x < high);
};
const ENDED = 'nightly-report, done at 14:05';

test('a reading moves no line by a step', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const sampling = follow(page, ENDED, 900);
    for (let i = 0; i < 3; i += 1) {
        await page.waitForTimeout(200);
        await press(page, 'New reading');
    }
    for (const { by, elapsed } of steps(await sampling)) {
        // Time itself moves the line, by less than a pixel a second.
        expect(Math.abs(by)).toBeLessThan(0.6 + elapsed / 1000);
    }
});

for (const interrupted of [false, true]) {
    test(`another range slides the lines, ${interrupted ? 'also through' : 'with no'} a reading`,
        async ({ page, gallery }) => {
            await open(page, gallery);
            await settled(page);
            const slide = await page.evaluate(() => parseFloat(getComputedStyle(
                document.documentElement).getPropertyValue('--time-slide')));
            const sampling = follow(page, ENDED, 'arrival');
            await page.waitForTimeout(150);
            await press(page, '1 h');
            if (interrupted) {
                await page.waitForTimeout(60);
                await press(page, 'New reading');
            }
            const found = await sampling;
            const travel = found.at(-1)!.x - found[0]!.x;
            expect(travel).toBeGreaterThan(100);
            for (const { by, elapsed } of steps(found)) {
                // Always the same way, and never faster than the curve: ease-settle
                // is at its fastest near the start, 4.1 times the average.
                expect(by).toBeGreaterThan(-0.6);
                expect(by).toBeLessThan(travel * Math.min(1, 4.1 * elapsed / slide) + 1);
            }
            expect(between(found).length).toBeGreaterThanOrEqual(2);
        });
}

test('a run that a shorter range leaves out slides away first', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    const name = 'publisher, revision 1, failed at 13:40, boom';
    const old = line(page, name);
    await expect(old).toHaveCount(0);
    await press(page, '1 h');
    await expect(old).toHaveCount(1);
    await expect(timeline(page)).not.toHaveAttribute('data-sliding');
    const sampling = follow(page, name, 'arrival');
    await page.waitForTimeout(150);
    await press(page, '15 min');
    const found = await sampling;
    expect(found.at(-1)!.x).toBeLessThan(found[0]!.x - 20);
    expect(between(found).length).toBeGreaterThanOrEqual(2);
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

const hide = (page: Page, hidden: boolean) => page.evaluate(value => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
    document.dispatchEvent(new Event('visibilitychange'));
}, hidden);
/** Press without moving the focus or the pointer. */
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
    .evaluate(button => (button as HTMLButtonElement).click());

test('back from a hidden tab the present is there, without moving', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    await hide(page, true);
    await expect(timeline(page)).not.toHaveAttribute('data-settled');
    await hide(page, false);
    // Drawn again, but with nothing new: it is still not the time to move.
    await click(page, 'Draw again');
    await frames(page);
    await expect(timeline(page)).not.toHaveAttribute('data-settled');
    // The first reading after the return lands at once.
    await click(page, 'Start a replica');
    expect(await animations(page)).toBe(0);
    await settled(page);
    expect(await animations(page)).toBe(0);
});

test('nothing moves when the first data arrives', async ({ page, gallery }) => {
    await open(page, `${gallery}?late`);
    const events = page.getByTestId('component-Timeline').getByRole('list');
    await frames(page);
    await expect(timeline(page)).not.toHaveAttribute('data-settled');
    await expect(events).not.toHaveAttribute('data-settled');
    await click(page, 'New reading');
    expect(await animations(page)).toBe(0);
    await settled(page);
    await expect(events).toHaveAttribute('data-settled');
    expect(await animations(page)).toBe(0);
});

test('hidden longer than the range, the lines are there at the return', async (
    { page, gallery },
) => {
    await page.addInitScript(() => {
        const real = performance.now.bind(performance);
        const skipped = window as unknown as { skipped?: number };
        performance.now = () => real() + (skipped.skipped ?? 0);
    });
    await open(page, gallery);
    await settled(page);
    await hide(page, true);
    await page.evaluate(() => { (window as unknown as { skipped: number }).skipped = 1_200_000; });
    await hide(page, false);
    await frames(page, 2);
    expect(Math.abs(await shift(page))).toBeLessThan(1);
    const running = line(page, 'publisher, revision 1, running since 14:04');
    const covered = await running.evaluate(button => {
        const row = button.closest('[data-row]')!.getBoundingClientRect();
        const middle = row.top + row.height / 2;
        return [0.05, 0.5, 0.95].every(part =>
            document.elementFromPoint(row.left + row.width * part, middle) === button);
    });
    expect(covered).toBe(true);
});

/** The properties in transition, and how far the row below is from the top. */
const below = (page: Page) => page.getByTestId('component-Folding')
    .getByText('below', { exact: true }).evaluate(name => ({
        top: name.getBoundingClientRect().top + window.scrollY,
        moving: document.getAnimations()
            .map(animation => (animation as CSSTransition).transitionProperty),
    }));

test('what is left out and what waits open and close like a row', async ({ page, gallery }) => {
    await open(page, gallery);
    const folding = page.getByTestId('component-Folding');
    await expect(folding.getByRole('region')).toHaveAttribute('data-settled');
    const more = folding.getByText('and 3 more');
    const waiting = folding.getByText('2 waiting for a slot');
    const closed = (await below(page)).top;
    await click(page, 'Fold rows');
    expect((await below(page)).moving).toContain('height');
    await expect.poll(async () => (await below(page)).top).toBe(closed + 20);
    await expect(waiting).toBeVisible();
    await click(page, 'Fold rows');
    // Still there while it closes.
    await expect(more).toBeVisible();
    expect((await below(page)).moving).toContain('height');
    await expect(more).toBeHidden();
    await expect(waiting).toBeHidden();
    await expect.poll(async () => (await below(page)).top).toBe(closed);
});

test('the focus stays in the drawing when its line leaves', async ({ page, gallery }) => {
    await open(page, gallery);
    await settled(page);
    // A whole row leaves: the nearest one takes the focus.
    await line(page, 'cleanup, failed at 14:09, boom').focus();
    await click(page, 'Remove cleanup');
    await expect(line(page, 'nightly-report, done at 14:05')).toBeFocused();
    await expect(page.getByTestId('read')).toHaveText(/nightly-report-1/);
    // A run leaves its row: the most recent one of the row takes it.
    await press(page, '1 h');
    await expect(timeline(page)).not.toHaveAttribute('data-sliding');
    await line(page, 'publisher, revision 1, failed at 13:40, boom').focus();
    await click(page, '15 min');
    await expect(line(page, 'publisher, revision 1, running since 14:04')).toBeFocused();
    await expect(page.getByTestId('read')).toHaveText(/publisher-2/);
});

test('the nearest row of now takes the focus, not of when it came',
    async ({ page, gallery }) => {
        await open(page, gallery);
        await settled(page);
        await line(page, 'cleanup, failed at 14:09, boom').focus();
        // A row right under the focused one, which was not there when it got the focus.
        await click(page, 'Add a workload');
        await click(page, 'Remove the jobs');
        await expect(timeline(page).getByRole('button', { name: /^forecaster,/ })).toBeFocused();
    });

test('a name whose first row has closed gives the focus to a row of its own',
    async ({ page, gallery }) => {
        await open(page, `${gallery}?links`);
        await settled(page);
        await click(page, 'Add a pair');
        const rows = timeline(page).locator('[data-row$=":pair"]');
        await expect(rows).toHaveCount(2);
        await timeline(page).getByRole('link', { name: 'pair' }).focus();
        await click(page, 'Retire the first of the pair');
        await expect(rows).toHaveCount(1);
        await click(page, 'Forget the pair');
        await expect(rows.getByRole('button')).toBeFocused();
    });

for (const rows of [false, true]) {
    test(`a name with no rows keeps the focus in the drawing${rows ? ' once it has some' : ''}`,
        async ({ page, gallery }) => {
            await open(page, `${gallery}?links`);
            await settled(page);
            await click(page, 'Add a waiting workload');
            await timeline(page).getByRole('link', { name: 'waiting' }).focus();
            const own = timeline(page).locator('[data-row$=":waiting"]');
            await expect(own).toHaveCount(0);
            if (rows) {
                await click(page, 'Give it a slot');
                await expect(own).toHaveCount(1);
                await click(page, 'Forget the waiting workload');
                await expect(own.getByRole('button')).toBeFocused();
            } else {
                await click(page, 'Remove the waiting workload');
                // The nearest row: the first of those below.
                await expect(timeline(page).locator('[data-row="0:collector"] button').last())
                    .toBeFocused();
            }
        });
}

test('only a row that opens ends with a chevron', async ({ page, gallery }) => {
    await open(page, gallery);
    const rows = page.getByTestId('component-WorkloadRow');
    await expect(rows.getByRole('link').locator('svg[data-chevron]')).toHaveCount(1);
    await expect(rows.locator('svg[data-chevron]')).toHaveCount(1);
    // A long reason gives way, not the time beside it.
    const chip = rows.getByText('14:09', { exact: true });
    expect((await chip.boundingBox())!.height).toBeLessThan(30);
});

test('the focus goes to the heading when scaling stops being allowed',
    async ({ page, gallery }) => {
        await open(page, gallery);
        await page.getByTestId('component-Scale').getByRole('button', { name: 'One more' }).focus();
        await click(page, 'Stop allowing scaling');
        await expect(page.getByRole('heading', { level: 1 }).first()).toBeFocused();
    });

test('a choice answers over a field of height', async ({ page, gallery }) => {
    await open(page, gallery);
    const option = page.getByTestId('component-Choice').getByRole('button', { name: 'YAML' });
    await option.scrollIntoViewIfNeeded();
    expect((await option.boundingBox())!.height).toBe(36);
    const answers = await option.evaluate(button => {
        const { left, top, bottom } = button.getBoundingClientRect();
        return [top - 3.5, bottom + 3.5]
            .every(y => document.elementFromPoint(left + 20, y) === button);
    });
    expect(answers).toBe(true);
});

test('a stepper at its limit keeps the focus and says the value once', async (
    { page, gallery },
) => {
    await open(page, gallery);
    const stepper = page.getByTestId('component-Stepper').getByRole('group', { name: 'Replicas' });
    const more = stepper.getByRole('button', { name: 'One more' });
    await expect(more).toHaveAttribute('aria-disabled', 'true');
    await more.focus();
    await page.keyboard.press('Enter');
    await expect(stepper.getByRole('status')).toHaveText('12 replicas');
    await stepper.getByRole('button', { name: 'One less' }).focus();
    await page.keyboard.press('Enter');
    await more.focus();
    await page.keyboard.press('Enter');
    await expect(more).toBeFocused();
    await expect(more).toHaveAttribute('aria-disabled', 'true');
    await expect(stepper.getByRole('status')).toHaveText('12 replicas');
    expect((await stepper.ariaSnapshot()).match(/12/g)).toHaveLength(1);
});

test('a field is described by its hint and its error', async ({ page, gallery }) => {
    await open(page, gallery);
    const field = page.getByTestId('component-Field');
    await expect(field.getByRole('textbox', { name: 'interval' }))
        .toHaveAccessibleDescription('was 5.0');
    await expect(field.getByRole('textbox', { name: 'Replicas' }))
        .toHaveAccessibleDescription('Must be a whole number, 0 or more');
    await expect(field.getByRole('textbox', { name: 'port' }))
        .toHaveAccessibleDescription('default 1 to 65535');
});

test('a choice among several keeps a value that is not among them', async ({ page, gallery }) => {
    await open(page, gallery);
    const agent = page.getByRole('combobox', { name: 'collector agent' });
    await expect(agent).toHaveAccessibleDescription('Was Publisher');
    await agent.selectOption('Publisher');
    await expect(agent).toHaveValue('Publisher');
    await press(page, 'Use another agent');
    await expect(agent).toHaveValue('Gone');
    await expect(agent.locator('option')).toHaveCount(4);
});

test('what is ticked can be ticked by its words, and is as large as a field', async (
    { page, gallery },
) => {
    await open(page, gallery);
    const check = page.getByRole('checkbox', { name: 'Remove 2 resources' });
    await expect(check).toBeChecked();
    const words = page.getByText('Remove 2 resources');
    await words.click();
    await expect(check).not.toBeChecked();
    const size = (await page.locator('label', { has: words }).boundingBox())!;
    expect(size.height).toBeGreaterThanOrEqual(44);
    await expect(page.getByRole('checkbox', { name: 'reset' }))
        .toHaveAccessibleDescription('No agent has it');
});

test('a value with line breaks has room for them', async ({ page, gallery }) => {
    await open(page, gallery);
    await expect(page.getByRole('textbox', { name: 'note' }))
        .toHaveValue('first line\nsecond line');
});

test('a change is read from and to', async ({ page, gallery }) => {
    await open(page, gallery);
    await expect(page.getByTestId('component-ChangeRow').locator('p').first())
        .toHaveText('from 5.0 to 10.0');
});

test('events are read as they are seen, newest first', async ({ page, gallery }) => {
    await open(page, gallery);
    const list = page.getByTestId('component-EventList').getByRole('list').first();
    const shown = list.getByRole('listitem');
    await expect(shown).toHaveText([/cleanup started/, /cleanup failed/, /started a replica/]);
    await expect(list).toHaveAttribute('data-settled');
    await click(page, 'Add an event');
    expect(await animations(page)).toBeGreaterThan(0);
    for (let i = 0; i < 2; i += 1) await click(page, 'Add an event');
    // The sixth is kept to be pushed out, and is not read.
    await expect(shown).toHaveCount(5);
    await expect(list.locator('li')).toHaveCount(6);
    await expect(shown.first()).toHaveText(/event 6/);
    await page.waitForTimeout(500);
    const tops = await list.locator('li').evaluateAll(items =>
        items.map(item => item.getBoundingClientRect().top));
    expect(tops).toEqual([...tops].sort((a, b) => a - b));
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
