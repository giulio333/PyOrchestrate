import type { Locator, Page } from '@playwright/test';
import { complaints } from './complaints';
import { CODE_WITH_ROUTES, EXAMPLE } from './manifest-page';
import { type Console, expect, test } from './server';

const REFUSED =
    'The orchestrator does not allow agent_classes: add it to its command permissions.';
const EARLIER = 'The orchestrator is of an earlier version, which has no agent_classes command: '
    + 'update it.';

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const fact = (page: Page) => page.getByTestId('fact');
const note = (page: Page) => page.getByTestId('note');
const box = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
const classes = (page: Page) => box(page, 'Classes').getByRole('link');
const link = (page: Page, name: string) =>
    page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name });
const red = (page: Page) => page.evaluate(
    () => getComputedStyle(document.documentElement).getPropertyValue('--bad').trim());

/** The cells of the paths, row by row. */
const paths = (page: Page) => box(page, 'How they are connected').locator('tbody tr')
    .evaluateAll(rows => rows.map(
        row => [...row.children].map(cell => cell.textContent)));

async function open(page: Page, console: Console, path = '/agents') {
    await page.goto(`${console.url}${path}`);
    await expect(heading(page)).toBeVisible();
}

const noSideways = (page: Page) => page.evaluate(
    () => document.documentElement.scrollWidth - innerWidth);

test.describe('the classes in use', () => {
    test.use({ options: { extras: ['classes'] } });

    test('what is wrong comes first, and leads to its page', async ({ page, console }) => {
        const found = complaints(page);
        await open(page, console);
        await expect(page).toHaveTitle('Agents | PyOrchestrate');
        await expect(link(page, 'Agents')).toHaveAttribute('aria-current', 'page');
        await expect(fact(page)).toHaveText('5 classes in use');
        await expect(note(page)).toHaveText('Sampler has a mistake in how it uses its template');
        await expect(classes(page)).toHaveCount(5);
        await expect(classes(page).first()).toContainText('Sampler');
        await expect(classes(page).first()).toContainText('Periodic, thread');
        await expect(classes(page).first()).toContainText('Reads the sensors of a floor.');
        await expect(classes(page).first()).toContainText('1 mistake');
        await expect(classes(page).nth(3)).toContainText('Nothing found');
        await page.waitForLoadState('networkidle');
        expect(found).toEqual([]);
        await classes(page).first().click();
        await expect(page).toHaveURL(`${console.url}/agents/__main__.Sampler`);
        await expect(link(page, 'Agents')).toHaveAttribute('aria-current', 'page');
        await expect(heading(page)).toBeFocused();
    });

    test('how they are connected, without a column that nothing fills', async ({ page, console }) => {
        await open(page, console);
        const table = box(page, 'How they are connected').getByRole('table');
        await expect(table.getByRole('columnheader')).toHaveText(['Service', 'Workload', 'Class']);
        expect(await paths(page)).toEqual([
            ['collector', 'collector', 'Collector'],
            ['', 'cleanup', 'Cleanup'],
            ['', 'nightly-report', 'Report'],
            ['', 'publisher', 'Publisher'],
            ['', 'sampler', 'Sampler'],
        ]);
    });

    test('the settings of the orchestrator', async ({ page, console }) => {
        await open(page, console);
        const settings = box(page, 'Orchestrator');
        await expect(settings.locator('dl > div')).toHaveText([
            'Worker slots5 of 12 in use', 'Run modedaemon', 'Commandsall', 'GatewayOff',
            'Start timeout30 s', 'Stop timeout10 s', 'Ready after0.5 s',
            'Event history5000 events',
        ]);
        await expect(settings).toContainText(
            'Only the worker slots can be changed while it runs. The rest is set when it starts.');
        await settings.getByRole('link', { name: 'Edit in the manifest' }).click();
        await expect(page).toHaveURL(`${console.url}/manifest`);
    });

    test('the last classes stay when nothing answers', async ({ page, console }) => {
        await open(page, console);
        await expect(classes(page)).toHaveCount(5);
        // Other workloads, whose classes cannot be read: those of before are still shown.
        await page.route('**/api/agent-classes', route => route.abort());
        const asked = page.waitForRequest('**/api/agent-classes');
        console.tell('rollout collector');
        await asked;
        await page.waitForRequest('**/api/workloads');
        await expect(classes(page)).toHaveCount(5);
        await console.stopEngine();
        await expect(page.getByText('The orchestrator is not answering'))
            .toBeVisible({ timeout: 15_000 });
        await expect(page.locator('[data-stale]').getByRole('link', { name: /Sampler/ })).toBeVisible();
    });

    test('a new class appears by itself', async ({ page, console }) => {
        await open(page, console);
        await expect(fact(page)).toHaveText('5 classes in use');
        console.tell('replace publisher');
        await expect(fact(page)).toHaveText('6 classes in use');
        await expect.poll(() => paths(page)).toEqual(expect.arrayContaining([
            ['', 'publisher', 'Lingering'], ['', 'publisher', 'Publisher Older revision']]));
    });

    test('on a phone, and in the dark', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.emulateMedia({ colorScheme: 'dark' });
        await open(page, console);
        await expect(classes(page)).toHaveCount(5);
        expect(await noSideways(page)).toBeLessThanOrEqual(0);
        expect(await red(page)).toBe('#ff6b5e');
        await expect(note(page)).toHaveCSS('color', 'rgb(255, 107, 94)');
    });
});

test.describe('with a gateway', () => {
    test.use({ options: { program: CODE_WITH_ROUTES } });

    test('a path starts from its Route', async ({ page, console }) => {
        await open(page, console);
        const table = box(page, 'How they are connected').getByRole('table');
        await expect(table.getByRole('columnheader'))
            .toHaveText(['Route', 'Service', 'Workload', 'Class']);
        expect(await paths(page)).toEqual([
            ['/status', 'reporter', 'reporter', 'Reporter'],
            ['reporter.localhost', 'reporter', 'reporter', 'Reporter'],
            ['', '', 'nightly', 'Reporter'],
        ]);
        await expect(fact(page)).toHaveText('1 class in use');
        await expect(box(page, 'Orchestrator')).toContainText(/Gateway127\.0\.0\.1:\d+/);
    });
});

test.describe('from a manifest', () => {
    test.use({ options: { program: EXAMPLE } });

    test('on a phone the table scrolls, and breaks no name', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await open(page, console);
        const names = box(page, 'How they are connected').locator('td span')
            .filter({ hasText: /disk|Disk/ });
        await expect(names).toHaveCount(8);
        for (const name of await names.all()) {
            expect((await name.boundingBox())!.height).toBeLessThan(30);
        }
        expect(await noSideways(page)).toBeLessThanOrEqual(0);
    });
});

test.describe('classes with one name', () => {
    test.use({ options: { extras: ['namesakes'] } });

    test('are told apart by their identifiers', async ({ page, console }) => {
        await open(page, console);
        await expect(classes(page)).toHaveCount(6);
        for (const id of ['__main__.made.<locals>.Made', '__main__.made.<locals>.Made#2']) {
            await expect(classes(page).getByText(id, { exact: true })).toBeVisible();
        }
        await expect(note(page)).toHaveText('No mistakes found');
    });
});

test.describe('without workloads', () => {
    test.use({ options: { empty: true } });

    test('says how to have one', async ({ page, console }) => {
        await open(page, console);
        await expect(fact(page)).toHaveText('No class in use');
        await expect(page.getByRole('main')).toContainText(
            'One appears when the orchestrator is given a Deployment or a Job');
        await expect(box(page, 'Classes')).toHaveCount(0);
        await expect(box(page, 'Orchestrator')).toContainText('0 of 12 in use');
    });
});

test.describe('without the permission', () => {
    test.use({ options: { commands: 'commands,ps,stats,history,list_workloads' } });

    test('says what to allow, and the other pages work', async ({ page, console }) => {
        await open(page, console);
        await expect(page.getByRole('main')).toContainText(REFUSED);
        await expect(box(page, 'Classes')).toHaveCount(0);
        // Nor is `status` allowed: the slots are known all the same.
        await expect(box(page, 'Orchestrator').locator('dl > div')).toHaveText(
            [/^Worker slots\d of 12 in use$/]);
        await expect(box(page, 'Orchestrator')).not.toContainText('set when it starts');
        await link(page, 'Overview').click();
        await expect(note(page)).not.toBeEmpty();
        await expect(page.getByRole('region', { name: 'Runs over time' })).toBeVisible();
    });
});

test('an earlier orchestrator is to be updated', async ({ page, console }) => {
    await page.route('**/api/agent-classes', route => route.fulfill(
        { status: 501, json: { detail: EARLIER } }));
    await open(page, console);
    await expect(page.getByRole('main')).toContainText(EARLIER);
    await expect(heading(page)).toHaveText('Agents');
});

test('the title is there, with the focus, before the classes are', async ({ page, console }) => {
    await page.goto(console.url);
    await page.route('**/api/agent-classes', () => {});
    await link(page, 'Agents').click();
    await expect(heading(page)).toHaveText('Agents');
    await expect(heading(page)).toBeFocused();
    await expect(fact(page)).toHaveText('Reading the classes');
    await page.unroute('**/api/agent-classes');
});

test('the range chosen is still there after the pages without a timeline', async ({
    page, console,
}) => {
    await page.goto(`${console.url}/?range=1h`);
    for (const name of ['Agents', 'Manifest', 'History', 'Agents']) {
        await link(page, name).click();
        await expect(heading(page)).toHaveText(name);
    }
    await link(page, 'Overview').click();
    await expect(page).toHaveURL(`${console.url}/?range=1h`);
});

const SAMPLER = '/agents/__main__.Sampler';
const CALLED = 'Methods PyOrchestrate calls';
const steps = (page: Page) => box(page, CALLED).getByRole('listitem');
/** The names of the methods under one of its titles. */
const under = (page: Page, title: string) => box(page, CALLED)
    .getByRole('list', { name: title, exact: true }).getByRole('listitem').locator('b');
const step = (page: Page, name: string) =>
    steps(page).filter({ has: page.getByText(`${name}()`, { exact: true }) });
/** The rows of a table, their cells side by side. */
const table = (page: Page, name: string) => box(page, name).locator('tbody tr')
    .evaluateAll(rows => rows.map(row => [...row.children].map(cell => cell.textContent)));
/** The colours of the sign of a step: full when it is written, a ring when it is not. */
const signOf = (page: Page, name: string) => step(page, name).locator('span').first()
    .evaluate(sign => {
        const { backgroundColor, boxShadow } = getComputedStyle(sign);
        return { full: backgroundColor, ring: boxShadow };
    });
const NONE = 'rgba(0, 0, 0, 0)';
/** The colour of some words, and whether they have the line of a docstring beside them. */
const looks = (words: Locator) => words.evaluate(element => {
    let lined = false;
    for (let at = element.parentElement!; !at.matches('li, section, main'); at = at.parentElement!) {
        lined ||= getComputedStyle(at, '::before').width === '2px';
    }
    return [getComputedStyle(element).color, lined ? 'a line' : 'no line'];
});
const INK = 'rgb(0, 0, 0)';
const SOFT = 'rgb(102, 106, 112)';
const GREEN = 'rgb(18, 135, 60)';

test.describe('the page of a class', () => {
    test.use({ options: { extras: ['classes'], server: ['--allow-control'] } });

    test('says what it is and what is wrong with it', async ({ page, console }) => {
        const found = complaints(page);
        await open(page, console, SAMPLER);
        await expect(page).toHaveTitle('Sampler | PyOrchestrate');
        await expect(heading(page)).toHaveText('Sampler');
        await expect(fact(page)).toHaveText('Periodic agent, in a thread');
        await expect(note(page)).toHaveText('cycle() must not be overridden');
        await expect(note(page)).toHaveCSS('color', 'rgb(217, 45, 32)');
        const checks = box(page, 'Checks').getByRole('listitem');
        await expect(checks).toHaveCount(1);
        await expect(checks.first()).toContainText(/Mistake\s*engine\.py:\d+/);
        await expect(checks.first()).toContainText('cycle() must not be overridden');
        await expect(checks.first()).toContainText('Move this code to runner().');
        await page.waitForLoadState('networkidle');
        expect(found).toEqual([]);
    });

    test('tells the methods that are written from those that can be', async ({
        page, console,
    }) => {
        await open(page, console, SAMPLER);
        await expect(box(page, CALLED).getByRole('heading', { level: 3 }))
            .toHaveText(['Used by this agent', 'You can also write']);
        await expect(under(page, 'Used by this agent')).toHaveText(['cycle()', 'runner()']);
        await expect(under(page, 'You can also write'))
            .toHaveText(['setup()', 'on_stop()', 'on_close()']);
        expect((await signOf(page, 'runner')).full).not.toBe(NONE);
        await expect(step(page, 'runner').locator('svg')).toBeVisible();
        const setup = await signOf(page, 'setup');
        expect(setup.full).toBe(NONE);
        expect(setup.ring).not.toBe('none');
        await expect(step(page, 'setup').locator('svg')).toHaveCount(0);
        await expect(step(page, 'setup')).toContainText('Override it to initialize what the agent needs');
        await expect(step(page, 'cycle')).toContainText('Must not be overridden');
        await expect(step(page, 'cycle').locator('svg')).toBeVisible();
        await expect(step(page, 'runner')).toContainText('Required');
        await expect(step(page, 'runner')).toContainText(/engine\.py:\d+/);
        await expect(step(page, 'runner')).toContainText('Read every sensor once.');
        await expect(step(page, 'runner')).toContainText('The work of the agent, repeated every');
        // Those of the template are told only to who writes one.
        await expect(box(page, CALLED)).not.toContainText('safe_cycle()');
    });

    test('a method that a mistake keeps from running is not said to run', async ({
        page, console,
    }) => {
        await open(page, console, SAMPLER);
        await expect(box(page, 'Used by').getByRole('link')).toContainText('Ready');
        await expect(step(page, 'runner')).not.toContainText('An agent is running');
        await expect(step(page, 'runner')).not.toContainText('Every execution_interval');
        expect((await signOf(page, 'runner')).full).not.toBe(GREEN);
    });

    test('what it offers, what it is set with and what it holds', async ({ page, console }) => {
        await open(page, console, SAMPLER);
        const capability = box(page, 'Capabilities').getByRole('listitem');
        await expect(capability).toContainText('reading(digits: int = ...)');
        await expect(capability).toContainText('float');
        await expect(capability).toContainText('The last reading');
        await expect(capability).toContainText('No side effects');
        await expect(capability).toContainText('Answers within 2 s');
        await expect(capability).not.toContainText('Open over HTTP');
        const method = box(page, 'Methods of its own').getByRole('listitem');
        await expect(method).toHaveCount(1);
        await expect(method).toContainText('average(values: list[float])');
        await expect(method).toContainText('Return the mean of some readings.');
        expect(await table(page, 'Settings')).toEqual([
            ['floor', 'str', 'Set in code', 'Your code'],
            ['execution_interval', 'float', '1', 'Periodic'],
            ['delay_compensation', 'bool', 'false', 'Periodic'],
            ['limit', 'int', '-1', 'Looping'],
            ['min_interval', 'float', '0', 'Looping'],
            ['logger_config', 'LoggerConfig', 'Not shown', 'Base'],
            ['validation_policy', 'ValidationPolicy', 'Not shown', 'Base'],
        ]);
        expect(await table(page, 'Attributes')).toEqual([['latest', 'float']]);
        await expect(box(page, 'Class').locator('dl > div')).toHaveText(
            ['Module__main__', /^Fileengine\.py(:\d+)?$/]);
        await expect(page.locator('body')).not.toContainText('default-secret');
    });

    test('a tip has its sign, lighter than the one of a mistake', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Collector');
        const tip = box(page, 'Checks').getByRole('listitem').filter({ hasText: 'Tip' });
        await expect(tip).toHaveCount(1);
        const { width, ring } = await tip.locator('span[aria-hidden]').evaluate(sign => {
            const dot = getComputedStyle(sign, '::after');
            return { width: dot.width, ring: dot.boxShadow };
        });
        expect(width).toBe('8px');
        expect(ring).not.toBe('none');
    });

    test('a class with nothing to say has no empty boxes', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Publisher');
        await expect(note(page)).toHaveText('Sends what was collected.');
        await expect(steps(page)).toHaveCount(4);
        for (const name of ['Checks', 'Capabilities', 'Methods of its own', 'Attributes']) {
            await expect(box(page, name)).toHaveCount(0);
        }
    });

    test('what is in the code is black, and a docstring has a line, all of it', async ({
        page, console,
    }) => {
        await page.emulateMedia({ colorScheme: 'light' });
        await open(page, console, '/agents/__main__.Sampler');
        const about = page.getByRole('main').locator('p').filter({ hasText: 'Reads the sensors' });
        expect(await looks(about)).toEqual([INK, 'a line']);
        const rest = page.getByRole('main').getByText('It keeps the last reading.');
        expect(await looks(rest)).toEqual([INK, 'a line']);
        const own = box(page, 'Methods of its own').locator('p');
        expect(await looks(own)).toEqual([INK, 'a line']);
        // The description of a capability is in the code too, and is no docstring.
        const [description, answers] = await box(page, 'Capabilities').locator('p').all();
        expect(await looks(description!)).toEqual([INK, 'no line']);
        expect(await looks(answers!)).toEqual([SOFT, 'no line']);
    });

    test('a docstring opens, and is only text', async ({ page, console }) => {
        await open(page, console, SAMPLER);
        const main = page.getByRole('main');
        // The mistake has taken its place under the title.
        await expect(main.getByText('Reads the sensors of a floor.')).toBeVisible();
        const rest = main.getByText('It keeps the last reading. <img src=x onerror=alert(1)>');
        await expect(rest).toBeHidden();
        await main.getByText('More', { exact: true }).click();
        await expect(rest).toBeVisible();
        await expect(page.locator('img')).toHaveCount(0);
    });

    test('leads to its workload', async ({ page, console }) => {
        const found = complaints(page);
        await open(page, console, SAMPLER);
        const row = box(page, 'Used by').getByRole('link');
        await expect(row).toHaveCount(1);
        await expect(row).toContainText('Ready');
        await expect(row.getByRole('img', { name: '1 of 1 ready' })).toBeVisible();
        await row.click();
        await expect(page).toHaveURL(`${console.url}/workloads/sampler`);
        await expect(heading(page)).toBeFocused();
        // Going back gives up what the page was still reading.
        await expect(box(page, 'Settings')).toBeVisible();
        await page.goBack();
        await expect(page).toHaveURL(`${console.url}${SAMPLER}`);
        await expect(heading(page)).toHaveText('Sampler');
        await page.waitForLoadState('networkidle');
        expect(found).toEqual([]);
    });

    test('during a rollout it is the older one, and then it is gone', async ({ page, console }) => {
        await open(page, console);
        await classes(page).filter({ hasText: 'Publisher' }).click();
        await expect(heading(page)).toHaveText('Publisher');
        await expect(heading(page)).toBeFocused();
        const row = box(page, 'Used by').getByRole('link');
        await expect(row).toContainText('Revision 1');
        await expect(row).not.toContainText('Older revision');
        console.tell('replace publisher');
        await expect(row).toContainText('Older revision');
        await row.focus();
        console.tell('finish publisher');
        await expect(heading(page)).toHaveText(
            'There is no agent class called "__main__.Publisher" in use', { timeout: 15_000 });
        await expect(heading(page)).toBeFocused();
        await page.getByRole('main').getByRole('link', { name: 'Agents' }).click();
        await expect(page).toHaveURL(`${console.url}/agents`);
    });

    test('a class that cannot be described says so, and what uses it', async ({ page, console }) => {
        await page.route('**/api/agent-classes', async route => {
            const response = await route.fetch();
            const answer = await response.json();
            answer.classes = answer.classes.map((entry: { id: string; name: string }) =>
                (entry.name === 'Sampler' ? {
                    id: entry.id, name: entry.name, module: '__main__', error: 'ValueError',
                    workloads: [{ name: 'sampler', type: 'deployment', current: true }],
                } : entry));
            await route.fulfill({ json: answer });
        });
        await open(page, console, SAMPLER);
        await expect(note(page)).toHaveText('It cannot be described');
        await expect(page.getByRole('main')).toContainText(
            'This class cannot be described (ValueError). '
            + 'The log of the orchestrator says why.');
        await expect(box(page, CALLED)).toHaveCount(0);
        await expect(box(page, 'Checks')).toHaveCount(0);
        await expect(box(page, 'Used by').getByRole('link')).toContainText('sampler');
        await expect(box(page, 'Class')).toContainText('__main__');
    });

    test('on a phone, in the dark and without motion', async ({ page, console }) => {
        const found = complaints(page);
        await page.setViewportSize({ width: 390, height: 844 });
        await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
        await open(page, console, SAMPLER);
        await expect(steps(page)).toHaveCount(5);
        expect(await noSideways(page)).toBeLessThanOrEqual(0);
        const more = await page.getByText('More', { exact: true }).boundingBox();
        expect(more!.height).toBeGreaterThanOrEqual(44);
        await expect(note(page)).toHaveCSS('color', 'rgb(255, 107, 94)');
        await page.waitForLoadState('networkidle');
        expect(found).toEqual([]);
    });
});

test.describe('the page of a class made of another', () => {
    test.use({ options: { extras: ['ticker'], server: ['--allow-control'] } });

    test('the method that repeats is green only while an agent runs', async ({ page, console }) => {
        await page.emulateMedia({ colorScheme: 'light' });
        await open(page, console, '/agents/__main__.Ticker');
        await expect(step(page, 'runner')).toContainText('Every execution_interval');
        await expect(step(page, 'runner')).toContainText('An agent is running');
        expect((await signOf(page, 'runner')).full).toBe(GREEN);
        expect((await signOf(page, 'setup')).full).not.toBe(GREEN);
        const scaled = await fetch(`${console.url}/api/workloads/ticker/scale`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"replicas": 0}',
        });
        expect(scaled.ok).toBe(true);
        await expect(step(page, 'runner')).not.toContainText('An agent is running');
        expect((await signOf(page, 'runner')).full).not.toBe(GREEN);
        await expect(box(page, 'Used by').getByRole('link')).toContainText('Stopped');
    });

    test('a sign says what it means under the pointer', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Ticker');
        await expect(step(page, 'runner')).toContainText('An agent is running');
        const means = {
            runner: 'Written in the code',
            setup: 'Written in the code',
            on_close: "Not written: the template's own is used",
        };
        for (const [name, words] of Object.entries(means)) {
            const tip = step(page, name).getByText(words, { exact: true });
            await expect(tip).toBeHidden();
            await step(page, name).locator('span').first().hover();
            await expect(tip).toBeVisible();
            // It stays for who goes on to it.
            await tip.hover();
            await expect(tip).toBeVisible();
            await heading(page).hover();
            await expect(tip).toBeHidden();
        }
    });

    test('a newer version of the class is not said to run before its rollout', async ({
        page, console,
    }) => {
        await open(page, console);
        console.tell('replace ticker');
        const newer = '__main__.newer_ticker.<locals>.NewerTicker';
        await classes(page).filter({ hasText: newer }).click();
        await expect(heading(page)).toHaveText(newer);
        const row = box(page, 'Used by').getByRole('link');
        await expect(row).toContainText('Not rolled out yet');
        await expect(step(page, 'runner')).not.toContainText('An agent is running');
        console.tell('finish ticker');
        await expect(step(page, 'runner')).toContainText('An agent is running', { timeout: 15_000 });
        await expect(row).not.toContainText('Not rolled out yet');
    });

    test('says where each method is from, and of what kind it is', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Ticker');
        await expect(under(page, 'Used by this agent'))
            .toHaveText(['setup()', 'runner()']);
        await expect(step(page, 'setup')).toContainText('In Counting');
        await expect(box(page, 'Class')).toContainText('ExtendsCounting');
        const method = (name: string) =>
            box(page, 'Methods of its own').getByRole('listitem').filter({ hasText: name });
        await expect(method('unit()')).toContainText('Static');
        await expect(method('unit()')).toContainText('In Counting');
        await expect(method('half')).toContainText('Property');
        await expect(method('_add()')).toContainText('Internal');
        await expect(method('_add()')).toContainText('No docstring yet.');
    });
});

test.describe('the page of a class in a process', () => {
    test.use({ options: { extras: ['drain'] } });

    test('tells a docstring from what PyOrchestrate says', async ({ page, console }) => {
        await page.emulateMedia({ colorScheme: 'light' });
        await open(page, console, '/agents/__main__.Drain');
        const words = (name: string) => step(page, name).locator('p');
        // What PyOrchestrate says is always there, and first.
        await expect(words('on_stop')).toHaveCount(2);
        await expect(words('on_stop').last()).toHaveText('Docstring: Say that the queue is closed.');
        expect(await looks(words('on_stop').last())).toEqual([INK, 'a line']);
        for (const name of ['on_stop', 'cycle', 'setup']) {
            await expect(words(name).first()).not.toContainText('Docstring');
            expect(await looks(words(name).first())).toEqual([SOFT, 'no line']);
        }
    });

    test('says where on_stop() runs, also when it is written', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Drain');
        await expect(step(page, 'on_stop')).toContainText('Say that the queue is closed.');
        await expect(step(page, 'on_stop')).toContainText(
            "this runs in the orchestrator's process, on a copy of the agent");
        await expect(step(page, 'cycle')).toContainText(
            'The work of the agent, repeated until it stops or reaches limit.');
    });

    for (const width of [1280, 390]) {
        test(`a long type breaks no other word at ${width} px`, async ({ page, console }) => {
            await page.setViewportSize({ width, height: 844 });
            await open(page, console, '/agents/__main__.Drain');
            const cells = box(page, 'Settings').locator('tbody th, td:nth-child(n + 3)');
            await expect(cells.first()).toHaveText('longest_waiting_batches');
            const words = await cells.evaluateAll(all => all
                .filter(cell => !cell.textContent!.includes(' '))
                .map(cell => {
                    const range = document.createRange();
                    range.selectNodeContents(cell);
                    return [cell.textContent, range.getBoundingClientRect().height < 30];
                }));
            expect(words.length).toBeGreaterThan(4);
            expect(words.filter(([, whole]) => !whole)).toEqual([]);
            expect(await noSideways(page)).toBeLessThanOrEqual(0);
        });
    }
});

test.describe('the page of a class that forgets a call to its template', () => {
    test.use({ options: { extras: ['hasty'] } });

    test('says so beside the method, and among the checks', async ({ page, console }) => {
        await page.emulateMedia({ colorScheme: 'light' });
        await open(page, console, '/agents/__main__.Hasty');
        const words = step(page, 'setup').getByText('super() not called', { exact: true });
        await expect(words).toBeVisible();
        await expect(words).toHaveCSS('color', 'rgb(217, 45, 32)');
        await expect(step(page, 'cycle')).not.toContainText('not called');
        const check = box(page, 'Checks').getByRole('listitem');
        await expect(check).toContainText('Mistake');
        await expect(check).toContainText('setup() does not call super().setup()');
    });
});

test.describe('the page of a pool', () => {
    test.use({ options: { extras: ['crew'] } });

    test('a method left to the template keeps its empty dot while it runs', async ({
        page, console,
    }) => {
        await page.emulateMedia({ colorScheme: 'light' });
        await open(page, console, '/agents/__main__.Crew');
        await expect(fact(page)).toHaveText('Pool agent, in a thread');
        // None is written: there is nothing to add to.
        await expect(under(page, 'You can write')).toHaveText(
            ['setup()', 'pre_runner()', 'post_runner()', 'on_stop()', 'on_close()']);
        await expect(step(page, 'pre_runner')).toContainText('An agent is running');
        const { full, ring } = await signOf(page, 'pre_runner');
        expect(full).toBe(NONE);
        expect(ring).toContain(GREEN);
        expect((await signOf(page, 'setup')).ring).not.toContain(GREEN);
        await expect(box(page, CALLED)).toContainText(
            'The agents inside the pool are not shown.');
    });
});

test.describe('the page of a class behind a gateway', () => {
    test.use({ options: { program: CODE_WITH_ROUTES } });

    test('tells where a capability is open', async ({ page, console }) => {
        await open(page, console, '/agents/__main__.Reporter');
        await expect(box(page, 'Capabilities').getByRole('listitem')).toContainText(
            'Answers within 30 s. Open over HTTP at /status and reporter.localhost.');
        // A Deployment and a Job.
        await expect(box(page, 'Used by').getByRole('link')).toHaveCount(2);
        await expect(page.locator('body')).not.toContainText('default-secret');
    });
});

test.describe('the page of one of two namesakes', () => {
    test.use({ options: { extras: ['namesakes'] } });

    test('is the one the address names, also when loaded again', async ({ page, console }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await open(page, console, '/agents/__main__.made.%3Clocals%3E.Made%232');
        for (const again of [false, true]) {
            if (again) await page.reload();
            await expect(heading(page)).toHaveText('__main__.made.<locals>.Made#2');
            await expect(note(page)).toHaveText('The second one.');
            await expect(box(page, 'Used by').getByRole('link')).toContainText('made-b');
        }
        expect(await noSideways(page)).toBeLessThanOrEqual(0);
    });
});

test('a class that is not in use', async ({ page, console }) => {
    await open(page, console, '/agents/Ghost');
    await expect(heading(page)).toHaveText('There is no agent class called "Ghost" in use');
    await expect(link(page, 'Agents')).toHaveAttribute('aria-current', 'page');
    await page.goto(`${console.url}/agents/100%25%`);
    await expect(heading(page)).toContainText('There is no agent class called');
    await page.goto(`${console.url}/agents/`);
    await expect(heading(page)).toHaveText('Agents');
});

test('nothing is said to be missing before the classes are read', async ({ page, console }) => {
    await page.route('**/api/agent-classes', () => {});
    await open(page, console, '/agents/__main__.Report');
    await expect(heading(page)).toHaveText('Report');
    await expect(fact(page)).toHaveText('Reading the class');
    await page.unroute('**/api/agent-classes');
    await page.route('**/api/agent-classes', route => route.fulfill(
        { status: 403, json: { detail: REFUSED } }));
    await page.reload();
    await expect(page.getByRole('main')).toContainText(REFUSED);
    await expect(heading(page)).toHaveText('Report');
});
