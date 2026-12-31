// The Map over an orchestrator whose agents call each other when they are told to.
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { complaints } from './complaints';
import { expect, type Program, test } from './server';

const PROGRAM = join(fileURLToPath(new URL('.', import.meta.url)), 'map_engine.py');
const WORKLOADS = { publisher: 1, workers: 3, collector: 2, lost: 1, nightly: 0 };

const engine = (...more: string[]): Program => ({
    prepare: async (_, port) => [PROGRAM, String(port), ...more],
    workloads: WORKLOADS,
});

test.use({ options: { program: engine() }, viewport: { width: 1440, height: 1000 } });

const map = (page: Page) => page.getByRole('region', { name: 'Connections' });
const part = (page: Page, name: string) => map(page).getByLabel(name, { exact: true });
const sentence = (page: Page) => page.getByTestId('sentence');
const signs = (page: Page) => page.getByRole('list', { name: 'Signs' });
const note = (page: Page) => page.getByTestId('note');

/** The parts that are not dark, by name. */
const litParts = (page: Page) => map(page).locator(':is(a, button)[data-lit]')
    .evaluateAll(found => found.map(item => item.getAttribute('aria-label')).sort());

async function open(page: Page, url: string) {
    await page.goto(`${url}/map`);
    await expect(map(page)).toBeVisible();
}

const OUTSIDE = ['HTTP clients', 'AI assistant', 'CLI', 'This console'];
const INSIDE = [
    'Gateway', 'Command interface', 'Route /reports', 'Service reports', 'Service store',
    'Service archive', 'Deployment workers', 'Deployment publisher', 'Deployment collector',
    'Deployment lost', 'Job nightly', 'ConfigMap site',
];

test('every part is there, inside and outside', async ({ page, console }) => {
    const found = complaints(page);
    await open(page, console.url);
    await expect(page.getByTestId('fact')).toHaveText('4 deployments, 1 job, 2 services');
    await expect(note(page)).toHaveText('lost calls archive, which is not registered');
    for (const name of OUTSIDE) {
        await expect(map(page).getByRole('button', { name, exact: true })).toBeVisible();
    }
    for (const name of INSIDE) {
        await expect(map(page).getByRole('link', { name, exact: true })).toBeVisible();
    }
    await expect(map(page).getByRole('link')).toHaveCount(INSIDE.length);
    await expect(part(page, 'Service archive')).toContainText('Not registered');
    await expect(map(page)).toContainText('7 of 20 slots in use');
    await expect(part(page, 'Deployment workers')).toContainText('×3 ReportWorker');
    await page.waitForLoadState('networkidle');
    expect(found).toEqual([]);
});

test('the heading keeps the focus when the connections arrive', async ({ page, console }) => {
    let release = () => {};
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/connections', async route => {
        await held;
        await route.continue();
    });
    await page.goto(console.url);
    await page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: 'Map' }).click();
    const heading = page.getByRole('heading', { level: 1, name: 'Map' });
    await expect(page.getByTestId('fact')).toHaveText('Reading the connections');
    await expect(heading).toBeFocused();
    release();
    await expect(map(page)).toBeVisible();
    await expect(heading).toBeFocused();
});

test('a line turns green when the call is made, and nothing moves', async ({ page, console }) => {
    await open(page, console.url);
    const collector = part(page, 'Deployment collector');
    const says = (words: RegExp) => expect(collector).toHaveAccessibleDescription(words);
    await says(/collector can call save of store, and has not tried yet/);
    await expect(signs(page)).not.toContainText('Has called');
    const places = () => map(page).locator('a, button').evaluateAll(all => all.map(item =>
        [item.getAttribute('aria-label'), item.getAttribute('style')]));
    const before = await places();
    // The dots of this console, that is always calling.
    const dots = map(page).locator('circle[class*=dot]');
    await expect(dots).toHaveCount(2);

    console.tell('call collector');
    await says(/collector calls save of store/);
    await expect(dots).toHaveCount(4);
    expect(await places()).toEqual(before);
    // It is told of for ten seconds.
    await expect(dots).toHaveCount(2, { timeout: 15_000 });
    await expect(signs(page)).toContainText('Has called');
    await says(/collector calls save of store/);
    expect(await places()).toEqual(before);
});

test('a call that finds no Service is red, and says why', async ({ page, console }) => {
    await open(page, console.url);
    await expect(signs(page)).not.toContainText('Refused');
    console.tell('call lost');
    await expect(note(page)).toHaveText('lost could not reach archive');
    await expect(signs(page)).toContainText('Refused');
    await part(page, 'Deployment lost').hover();
    await expect(sentence(page)).toContainText('lost could not reach archive.');
    await expect(sentence(page)).toContainText(
        /There is no Service with this name\. Written in map_engine\.py, line \d+\./);

    console.tell('register-archive');
    await expect(part(page, 'Service archive')).not.toContainText('Not registered');
    console.tell('call lost');
    await expect(part(page, 'Deployment lost'))
        .toHaveAccessibleDescription(/lost calls save of archive\./);
    await expect(note(page)).toBeEmpty();
    await expect(signs(page)).not.toContainText('Refused');
});

test('calls that end with an error are told apart, and stay in sight', async ({ page, console }) => {
    await open(page, console.url);
    const collector = part(page, 'Deployment collector');
    // The parts, that no error is to move.
    const places = () => map(page).locator('a, button').evaluateAll(all => all.map(item =>
        [item.getAttribute('aria-label'), item.getAttribute('style')]));
    const before = await places();
    const marks = map(page).locator('span[class*=mark]');
    const color = (kind: string) => map(page).locator(`path[class*=${kind}][class*=line]`);

    console.tell('call collector 700');
    await expect(marks).toHaveText(['! 1']);
    await expect(signs(page)).toContainText('Expected error in the last 5 seconds');
    await expect(color('expected')).toHaveCount(1);
    await expect(collector).toHaveAccessibleDescription(
        /A call to store ended with an expected error, store_full: At most 100\./);
    await expect(note(page)).toHaveText('lost calls archive, which is not registered');

    console.tell('call collector -1');
    await expect(marks).toHaveText(['✕ 1']);
    await expect(signs(page)).toContainText('Failed in the last 5 seconds');
    await expect(color('failed')).toHaveCount(1);
    await expect(note(page)).toHaveText('A call of collector to store failed');
    for (let i = 0; i < 20; i += 1) console.tell('call collector');
    await page.goto(`${console.url}/workloads/publisher`);
    await expect(page.getByRole('region', { name: 'Capabilities' })).toContainText(
        /Called .+ · 22 calls · 1 expected error \(last: store_full\) · 1 failed/);
    await page.goBack();
    await expect(marks).toHaveText(['✕ 1']);
    await collector.hover();
    await expect(sentence(page)).toContainText(
        'A call to store failed: RuntimeError: Less than nothing.');
    await expect(map(page).getByText('save', { exact: true })).toBeVisible();
    await part(page, 'Deployment workers').hover();
    await expect(marks.locator('..')).toHaveCSS('opacity', '0.13');
    await page.mouse.move(5, 5);
    expect(await places()).toEqual(before);
});

test('the line of a client is there while its calls fail', async ({ page, console }) => {
    await open(page, console.url);
    const failing = map(page).locator('path[class*=line][class*=failed]');
    await expect(failing).toHaveCount(0);
    console.tell('fail cli');
    await expect(failing).toHaveCount(1);
    await expect(failing).toHaveCSS('opacity', '1');
    await expect(map(page).locator('span[class*=mark]')).toHaveText(['✕ 1']);
    await part(page, 'CLI').hover();
    await expect(sentence(page)).toContainText('A call to store failed: RuntimeError');
});

test('pointing at a workload tells what it offers', async ({ page, console }) => {
    await open(page, console.url);
    await expect(part(page, 'Deployment publisher')).toContainText('save()');
    await part(page, 'Deployment publisher').hover();
    await expect(map(page).getByText('What others can call on store')).toBeVisible();
    await expect(map(page).getByText('Keep a reading')).toBeVisible();
    await part(page, 'Deployment publisher').click();
    const offered = page.getByRole('region', { name: 'Capabilities' });
    await expect(offered).toContainText('Service store');
    await expect(offered.getByRole('listitem').first()).toContainText('save(value?: integer) → integer');
    await expect(offered).toContainText('Never called');
});

test('pointing lights only what is connected', async ({ page, console }) => {
    await open(page, console.url);
    await expect(sentence(page)).toContainText('Point at anything to follow its connections.');
    await part(page, 'Service store').hover();
    expect(await litParts(page)).toEqual(
        ['AI assistant', 'CLI', 'Command interface', 'Deployment collector', 'Deployment publisher',
            'Service store']);
    await expect(sentence(page)).toContainText('store is the way into publisher.');
    await expect(sentence(page)).toContainText('collector can call it.');
    await expect(map(page).getByText('save', { exact: true })).toBeVisible();
    await expect(part(page, 'Deployment workers')).toHaveCSS('opacity', '0.13');
    await page.mouse.move(5, 5);
    await expect(part(page, 'Deployment workers')).toHaveCSS('opacity', '1');
    expect(await litParts(page)).toEqual([]);
});

test('the keyboard goes through every part, from left to right', async ({ page, console }) => {
    await open(page, console.url);
    const names = await map(page).locator('a, button')
        .evaluateAll(all => all.map(item => item.getAttribute('aria-label')));
    expect(names.slice(0, 7)).toEqual([...OUTSIDE, 'Gateway', 'Command interface', 'Route /reports']);
    await page.getByRole('heading', { level: 1 }).focus();
    for (const name of names) {
        await page.keyboard.press('Tab');
        const focused = part(page, name!);
        await expect(focused).toBeFocused();
        expect(await litParts(page)).toContain(name);
        // What is read is what the part is described with.
        const title = await sentence(page).locator('p').first().textContent();
        await expect(focused).toHaveAccessibleDescription(new RegExp(
            title!.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    }
    await page.keyboard.press('Escape');
    expect(await litParts(page)).toEqual([]);
});

test('the last to move is followed, the pointer or the focus', async ({ page, console }) => {
    await open(page, console.url);
    await part(page, 'Deployment collector').hover();
    await expect(sentence(page)).toContainText('collector can call');
    await part(page, 'Deployment lost').focus();
    await page.keyboard.press('Tab');
    await expect(part(page, 'Job nightly')).toBeFocused();
    await expect(sentence(page)).toContainText('nightly can call');
    await page.mouse.move(5, 5);
    await expect(sentence(page)).toContainText('nightly can call');
    await part(page, 'Deployment workers').hover();
    await expect(sentence(page)).toContainText('workers is reached as reports.');
});

test('each part opens its page, and back is the map', async ({ page, console }) => {
    await open(page, console.url);
    for (const [name, path] of [
        ['Deployment collector', '/workloads/collector'], ['Job nightly', '/workloads/nightly'],
        ['Service store', '/manifest'], ['Route /reports', '/manifest'],
        ['ConfigMap site', '/manifest'], ['Gateway', '/manifest'], ['Command interface', '/agents'],
    ] as const) {
        await part(page, name).click();
        await expect(page).toHaveURL(`${console.url}${path}`);
        await page.goBack();
        await expect(map(page)).toBeVisible();
    }
});

test('a client stays lit until Esc, or until it is pressed again', async ({ page, console }) => {
    await open(page, console.url);
    const client = part(page, 'AI assistant');
    await client.click();
    await expect(client).toHaveAttribute('aria-pressed', 'true');
    await page.mouse.move(5, 5);
    const lit = ['AI assistant', 'Command interface', 'Deployment publisher', 'Deployment workers',
        'Service reports', 'Service store'];
    expect(await litParts(page)).toEqual(lit);
    await expect(sentence(page)).toContainText('An AI assistant calls the Services.');
    await page.keyboard.press('Escape');
    await expect(client).toHaveAttribute('aria-pressed', 'false');
    expect(await litParts(page)).toEqual([]);
    await client.click();
    await client.click();
    await page.mouse.move(5, 5);
    expect(await litParts(page)).toEqual([]);
});

test('an assistant goes to the Services', async ({ page, console }) => {
    await open(page, console.url);
    await expect(part(page, 'AI assistant')).toContainText('Not seen yet');
    console.tell('invoke mcp_server');
    await expect(part(page, 'AI assistant')).toContainText('MCP, now');
    // From the assistant to its door, and from there to the Service; and this console.
    await expect(map(page).locator('circle[class*=dot]')).toHaveCount(6);
    await part(page, 'Service store').hover();
    await expect(sentence(page)).toContainText('Called by an AI assistant.');
});

test('many workloads and odd names', async ({ page, console }) => {
    await open(page, console.url);
    console.tell('odd-names');
    const odd = part(page, 'Deployment a/b <i>x</i>');
    await expect(odd).toContainText('a/b <i>x</i>');
    await expect(map(page).locator('i')).toHaveCount(0);
    const long = part(page, `Deployment ${'e'.repeat(120)}`);
    await expect(long).toBeVisible();
    await long.hover();
    await expect(sentence(page)).toContainText(`${'e'.repeat(120)} is reached as`);
    await odd.click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('a/b <i>x</i>');
    await page.goBack();

    console.tell('many');
    await expect(map(page).getByRole('link', { name: /^Deployment many-/ })).toHaveCount(60);
    const wide = () => page.evaluate(() =>
        document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(await wide()).toBe(0);
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    const last = part(page, 'Service archive');
    await last.hover();
    await expect(sentence(page)).toContainText('archive is not registered.');
    const [end, bar] = [await last.boundingBox(), await sentence(page).boundingBox()];
    expect(end!.y + end!.height).toBeLessThan(bar!.y);
});

test('the sentence hides no part that has the focus', async ({ page, console }) => {
    await page.setViewportSize({ width: 1440, height: 700 });
    await open(page, console.url);
    console.tell('many');
    const many = map(page).getByRole('link', { name: /^Deployment many-/ });
    await expect(many).toHaveCount(60);
    await many.first().focus();
    for (let i = 1; i < 25; i += 1) {
        await page.keyboard.press('Tab');
        const hidden = await many.nth(i).evaluate(item => {
            const bar = document.querySelector('[data-testid=sentence]')!;
            return item.matches(':focus')
                ? item.getBoundingClientRect().bottom - bar.getBoundingClientRect().top : NaN;
        });
        expect(hidden).toBeLessThanOrEqual(0);
    }
});

test('a sentence of many lines does not flicker under the pointer', async ({ page, console }) => {
    await page.setViewportSize({ width: 1240, height: 700 });
    await open(page, console.url);
    console.tell('talker');
    const talker = part(page, 'Deployment talker');
    await talker.scrollIntoViewIfNeeded();
    // Its last pixels just over the bar, as it is with nothing pointed at.
    await page.evaluate(() => {
        const item = document.querySelector('[aria-label="Deployment talker"]')!;
        const bar = document.querySelector('[data-testid=sentence]')!;
        scrollBy(0, item.getBoundingClientRect().bottom - bar.getBoundingClientRect().top - 4);
    });
    const [at, bar] = [await talker.boundingBox(), await sentence(page).boundingBox()];
    await sentence(page).evaluate(item => {
        const counted = window as unknown as { changes: number };
        counted.changes = 0;
        new MutationObserver(() => { counted.changes += 1; })
            .observe(item, { subtree: true, childList: true, characterData: true });
    });
    await page.mouse.move(at!.x + 30, bar!.y - 8);
    await expect(sentence(page)).toContainText('talker can call');
    await page.waitForTimeout(1000);
    expect((await sentence(page).boundingBox())!.height).toBeGreaterThan(bar!.height);
    // The two lines of the one sentence.
    expect(await page.evaluate(() => (window as unknown as { changes: number }).changes))
        .toBeLessThanOrEqual(2);
});

test('nothing is cut or wider than the window, at any width', async ({ page, console }) => {
    await open(page, console.url);
    for (const width of [1200, 1300, 1660, 2200]) {
        await page.setViewportSize({ width, height: 900 });
        await expect.poll(() => map(page).evaluate(item => item.clientWidth))
            .toBe(Math.min(1660, width - 80));
        const { over, cut } = await map(page).evaluate(item => ({
            over: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            cut: [...item.querySelectorAll('a span')]
                .filter(text => text.scrollWidth > text.clientWidth + 1 && !text.querySelector('*'))
                .map(text => text.textContent),
        }));
        expect(over).toBe(0);
        expect(cut).toEqual([]);
    }
});

test('on a phone it is a list with the same sentences', async ({ page, console }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto(`${console.url}/map`);
    const items = page.getByRole('main').getByRole('listitem');
    await expect(items).toHaveCount(5);
    await expect(map(page)).toHaveCount(0);
    await expect(items.filter({ hasText: 'collector' }).first())
        .toContainText('collector can call save of store, and has not tried yet.');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await page.getByRole('main').getByRole('link', { name: 'nightly' }).click();
    await expect(page).toHaveURL(`${console.url}/workloads/nightly`);
});

test('with reduced motion nothing runs along the lines', async ({ page, console }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await open(page, console.url);
    console.tell('call collector');
    await expect(signs(page)).toContainText('Calling now');
    await expect(map(page).locator('circle[class*=dot]').first()).toBeHidden();
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
});

test.describe('what is not connected', () => {
    const title = (page: Page) => page.getByRole('heading', { level: 2, name: /^Not connected/ });
    const APART = ['Deployment idle', 'Deployment relay', 'ConfigMap spare', 'Job tidy'];
    /** The parts by name, each with its place. */
    const places = (page: Page) => map(page).locator('a, button').evaluateAll(all =>
        Object.fromEntries(all.map(item => {
            const { x, y } = item.getBoundingClientRect();
            return [item.getAttribute('aria-label')!, [x, y + scrollY]];
        })) as Record<string, [number, number]>);

    async function openWithSome(page: Page, console: { url: string; tell: (line: string) => void }) {
        await open(page, console.url);
        await expect(title(page)).toHaveCount(0);
        const before = await places(page);
        console.tell('unconnected');
        await expect(title(page)).toHaveText('Not connected 4');
        return before;
    }

    test('is in a list under the rest, with its number', async ({ page, console }) => {
        const before = await openWithSome(page, console);
        const after = await places(page);
        expect(after).toMatchObject(before);
        const top = (await title(page).boundingBox())!.y;
        const under = Object.keys(after).filter(name => after[name]![1] > top);
        expect(under).toEqual(APART);
        await expect(part(page, 'ConfigMap spare')).toHaveText('spareConfigMap');
        await expect(part(page, 'Job tidy')).toContainText('Job, running');
        await part(page, 'Job tidy').hover();
        await expect(sentence(page)).toContainText('tidy is connected to nothing.');
        await part(page, 'ConfigMap spare').hover();
        await expect(sentence(page)).toContainText('No workload takes values from spare.');
        expect(await litParts(page)).toEqual(['ConfigMap spare']);
        await part(page, 'Deployment idle').hover();
        await expect(map(page).getByText('idle has no Service, so nobody can call them')).toBeVisible();
        await part(page, 'ConfigMap spare').click();
        await expect(page).toHaveURL(`${console.url}/manifest`);
    });

    test('calls from the list, and nothing moves', async ({ page, console }) => {
        await openWithSome(page, console);
        const before = await places(page);
        const dots = map(page).locator('circle[class*=dot]');
        await expect(dots).toHaveCount(2);

        console.tell('call relay');
        await expect(dots).toHaveCount(4);
        await expect(part(page, 'Deployment relay'))
            .toHaveAccessibleDescription(/relay calls save of store\./);
        await expect(title(page)).toHaveText('Not connected 4');
        expect(await places(page)).toEqual(before);

        console.tell('call relay 0');
        await expect(note(page)).toHaveText('relay could not reach ledger');
        await expect(part(page, 'Service ledger')).toContainText('Not registered');
        const { 'Service ledger': ledger, ...others } = await places(page);
        expect(others).toEqual(before);
        expect(ledger![1]).toBeGreaterThan(before['Job tidy']![1]);
        await part(page, 'Deployment relay').hover();
        expect(await litParts(page)).toEqual(
            ['Deployment publisher', 'Deployment relay', 'Service ledger', 'Service store']);
    });

    test('comes last with the keyboard, row by row', async ({ page, console }) => {
        await page.setViewportSize({ width: 1440, height: 700 });
        await openWithSome(page, console);
        await part(page, 'ConfigMap site').focus();
        for (const name of APART) {
            await page.keyboard.press('Tab');
            await expect(part(page, name)).toBeFocused();
            expect(await litParts(page)).toEqual([name]);
            const [item, bar] = [
                await part(page, name).boundingBox(), await sentence(page).boundingBox()];
            expect(item!.height).toBeGreaterThanOrEqual(44);
            expect(item!.y + item!.height).toBeLessThanOrEqual(bar!.y);
        }
    });

    test('on a phone comes after the rest, under the same title', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 800 });
        await page.goto(`${console.url}/map`);
        const items = page.getByRole('main').getByRole('listitem');
        await expect(items).toHaveCount(5);
        await expect(title(page)).toHaveCount(0);
        console.tell('unconnected');
        await expect(title(page)).toHaveText('Not connected 4');
        await expect(items.getByRole('link')).toHaveText([
            'workers', 'publisher', 'collector', 'lost', 'nightly',
            'idle', 'relay', 'spare', 'tidy',
        ]);
        await expect(items.nth(7)).toContainText('No workload takes values from spare.');
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    });
});

test('the sentence stays in sight while a card is open', async ({ page, console }) => {
    await page.setViewportSize({ width: 1440, height: 700 });
    await open(page, console.url);
    await part(page, 'Deployment workers').hover();
    await expect(map(page).getByText('What others can call on reports')).toBeVisible();
    // What is drawn there: it lets the pointer through, so it is asked to take it.
    expect(await sentence(page).evaluate(item => {
        item.style.pointerEvents = 'auto';
        const { x, y } = item.querySelector('p')!.getBoundingClientRect();
        return [20, 400].map(right => item.contains(document.elementFromPoint(x + right, y + 10)));
    })).toEqual([true, true]);
});

test('a workload that is removed goes, with its lines', async ({ page, console }) => {
    await open(page, console.url);
    await part(page, 'Deployment collector').hover();
    console.tell('remove collector');
    await expect(part(page, 'Deployment collector')).toHaveCount(0);
    await expect(sentence(page)).toContainText('Everything the orchestrator runs');
    await expect(part(page, 'Deployment workers')).toHaveCSS('opacity', '1');
    await expect(part(page, 'Service store')).toHaveAccessibleDescription(/Nothing calls it/);
});

test('another orchestrator starts from nothing', async ({ page, console }) => {
    await open(page, console.url);
    console.tell('call collector');
    const collector = part(page, 'Deployment collector');
    await expect(collector).toHaveAccessibleDescription(/collector calls save of store/);
    await part(page, 'AI assistant').click();
    await console.startEngine();
    await expect(collector).toHaveAccessibleDescription(/has not tried yet/, { timeout: 20_000 });
    await expect(part(page, 'AI assistant')).toHaveAttribute('aria-pressed', 'false');
});

test.describe('with the gateway off', () => {
    test.use({ options: { program: engine('--no-gateway') } });

    test('its door is there, and says so', async ({ page, console }) => {
        await open(page, console.url);
        await expect(part(page, 'Gateway')).toContainText('Off');
        await expect(part(page, 'Route /reports')).toHaveCount(0);
        await part(page, 'Gateway').hover();
        await expect(sentence(page)).toContainText('The gateway is off.');
    });
});

test.describe('where the connections are not allowed', () => {
    test.use({ options: { program: engine(
        '--commands', 'commands,ps,stats,history,list_workloads,get_manifest') } });

    test('the page says what to do, and the others go on', async ({ page, console }) => {
        await page.goto(`${console.url}/map`);
        await expect(page.getByRole('main')).toContainText(
            'The orchestrator does not allow connections: add it to its command permissions.');
        await expect(map(page)).toHaveCount(0);
        await page.getByRole('navigation', { name: 'Pages' })
            .getByRole('link', { name: 'Overview' }).click();
        await expect(page.getByTestId('fact')).toContainText('agents running');
    });
});

test.describe('calling from the console', () => {
    test.use({ options: { program: engine(), server: ['--allow-control'] } });

    test('a capability is called from a dialog of its workload', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/publisher`);
        const offered = page.getByRole('region', { name: 'Capabilities' });
        await offered.getByRole('button', { name: 'Try it' }).click();
        const dialog = page.getByRole('dialog', { name: 'save()' });
        await dialog.getByRole('textbox').fill('7');
        await dialog.getByRole('button', { name: 'Run', exact: true }).click();
        const answer = dialog.getByRole('region', { name: 'Answer' });
        await expect(answer.locator('pre')).toHaveText('7');
        await expect(answer).toContainText('From publisher');
        // Another reading of the engine leaves it open, and it starts empty again.
        await dialog.getByRole('button', { name: 'Close' }).click();
        await expect(dialog).toBeHidden();
        await offered.getByRole('button', { name: 'Try it' }).click();
        await expect(dialog.getByRole('textbox')).toHaveValue('');
        await expect(answer).toContainText('Nothing called yet');
    });

    test('an expected error is told before a call and in its answer', async ({ page, console }) => {
        await page.goto(`${console.url}/workloads/publisher`);
        const offered = page.getByRole('region', { name: 'Capabilities' });
        await expect(offered.getByRole('term')).toHaveText('store_full');
        await expect(offered.getByRole('definition'))
            .toHaveText('There is no room for a reading that large.');
        await offered.getByRole('button', { name: 'Try it' }).click();
        const dialog = page.getByRole('dialog', { name: 'save()' });
        await dialog.getByRole('textbox').fill('700');
        await dialog.getByRole('button', { name: 'Run', exact: true }).click();
        const answer = dialog.getByRole('region', { name: 'Answer' });
        await expect(answer).toContainText('store_full');
        await expect(answer).toContainText('At most 100');
        await expect(answer.locator('pre')).toContainText('"most": 100');
    });
});
