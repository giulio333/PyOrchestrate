// Optional browser regression of the manifest page. Needs Node 22 and Chrome, no packages:
//   PYTHON=.venv/bin/python node --test test/web_manifest_browser.cjs
// CHROME overrides the path of the browser.
const assert = require('node:assert/strict');
const { execFileSync, spawn } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { after, before, test } = require('node:test');

const ROOT = path.dirname(__dirname);
const PYTHON = path.resolve(process.env.PYTHON || 'python3');
const CHROME = process.env.CHROME || (process.platform === 'darwin'
    ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : 'google-chrome');
const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'manifest-page-'));
const env = { ...process.env, PYTHONPATH: ROOT };
const running = [];
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const PROGRAM = `
import sys
from pathlib import Path
from PyOrchestrate import (AgentTemplate, ConfigMapRef, ConfigMapSpec, DeploymentSpec,
    JobSpec, Orchestrator, RunMode)
from PyOrchestrate.core.agent import BaseThreadAgent

class Reporter(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        title: str = "default-secret"
        interval: float = 1.0
        output_dir: Path = Path("/tmp")
    config: Config
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

engine = Orchestrator(Orchestrator.Config(run_mode=RunMode.DAEMON,
    command_zmq_address="tcp://127.0.0.1:" + sys.argv[1]))
engine.start()
engine.apply_config_map(ConfigMapSpec("shared", {"title": "<img src=x onerror=alert(1)>"}))
config = Reporter.Config(output_dir=Path("/data"))
refs = {"title": ConfigMapRef("shared", "title")}
engine.apply(DeploymentSpec("reporter", AgentTemplate(Reporter, config, config_refs=refs), 1))
engine.apply(JobSpec("nightly", AgentTemplate(Reporter)))
engine.join()
`;

async function until(check, what, timeout = 15000) {
    const deadline = Date.now() + timeout;
    let last;
    while (Date.now() < deadline) {
        try {
            last = await check();
            if (last) return last;
        } catch (error) { last = error; }
        await sleep(100);
    }
    throw new Error(`${what} did not happen; last: ${last}`);
}

function freePort() {
    return new Promise(resolve => {
        const server = net.createServer().listen(0, '127.0.0.1', () => {
            const { port } = server.address();
            server.close(() => resolve(port));
        });
    });
}

function start(command, args, options = {}) {
    const child = spawn(command, args, { env, stdio: 'ignore', cwd: folder, ...options });
    child.ended = new Promise(resolve => child.once('exit', resolve));
    running.push(child);
    return child;
}

const python = (...args) => start(PYTHON, args);
const cli = (port, ...args) => execFileSync(PYTHON,
    ['-m', 'PyOrchestrate.cli', ...args, '--socket', `tcp://127.0.0.1:${port}`],
    { env, cwd: folder, encoding: 'utf8' });

class Page {
    static async open(port, url) {
        const answer = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' });
        const page = new Page();
        page.dialogs = [];
        page.errors = [];
        page.waiting = new Map();
        page.socket = new WebSocket((await answer.json()).webSocketDebuggerUrl);
        await new Promise(resolve => page.socket.addEventListener('open', resolve));
        page.socket.addEventListener('message', event => page.receive(JSON.parse(event.data)));
        for (const domain of ['Page', 'Runtime', 'Log']) await page.call(`${domain}.enable`);
        // The page stops reading in a hidden tab, and only one tab is in front.
        await page.call('Emulation.setFocusEmulationEnabled', { enabled: true });
        await page.call('Page.navigate', { url });
        await page.until('document.querySelector("#rollout li")', 'the page to load');
        return page;
    }

    receive(message) {
        if (message.method === 'Page.javascriptDialogOpening') {
            this.dialogs.push(message.params.message);
            this.call('Page.handleJavaScriptDialog', { accept: false });
        }
        if (message.method === 'Runtime.exceptionThrown') {
            this.errors.push(JSON.stringify(message.params.exceptionDetails));
        }
        // Refused requests are logged too, and are part of the scenarios.
        if (message.method === 'Log.entryAdded' && message.params.entry.source === 'security') {
            this.errors.push(message.params.entry.text);
        }
        const done = this.waiting.get(message.id);
        if (done) done(message);
    }

    call(method, params = {}) {
        const id = this.waiting.size + 1;
        const answer = new Promise(resolve => this.waiting.set(id, resolve));
        this.socket.send(JSON.stringify({ id, method, params }));
        return answer;
    }

    async run(expression) {
        const { result } = await this.call('Runtime.evaluate',
            { expression, awaitPromise: true, returnByValue: true });
        if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
        return result.result.value;
    }

    until(expression, what = expression) { return until(() => this.run(expression), what); }
    text(selector) { return this.run(`document.querySelector(${JSON.stringify(selector)}).innerText`); }
    disabled(selector) { return this.run(`document.querySelector(${JSON.stringify(selector)}).disabled`); }
    visible(selector) { return this.run(`!document.querySelector(${JSON.stringify(selector)}).hidden`); }
    click(selector) { return this.run(`document.querySelector(${JSON.stringify(selector)}).click()`); }
    yaml() { return this.run('document.querySelector("#yaml").value'); }

    field(...key) {
        return `[...document.querySelectorAll("[data-key]")].find(
            item => item.dataset.key === ${JSON.stringify(JSON.stringify(key))})`;
    }

    async fill(key, value) {
        await this.run(`(() => { const field = ${this.field(...key)}; field.focus();
            field.value = ${JSON.stringify(value)};
            field.dispatchEvent(new Event('change', { bubbles: true })); })()`);
    }

    async write(yaml) {
        await this.run(`(() => { const field = document.querySelector('#yaml');
            field.value = ${JSON.stringify(yaml)};
            field.dispatchEvent(new Event('input', { bubbles: true })); })()`);
    }

    // A real click: the pointer goes down, something may move, then it goes up.
    async press(selector, hold = 80) {
        const { x, y } = await this.run(`(() => {
            const element = document.querySelector(${JSON.stringify(selector)});
            element.scrollIntoView({ block: 'center' });
            const box = element.getBoundingClientRect();
            return { x: box.x + box.width / 2, y: box.y + box.height / 2 }; })()`);
        const event = { x, y, button: 'left', clickCount: 1 };
        await this.call('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
        await this.call('Input.dispatchMouseEvent', { type: 'mousePressed', ...event });
        await sleep(hold);
        await this.call('Input.dispatchMouseEvent', { type: 'mouseReleased', ...event });
    }

    keys(text) { return this.call('Input.insertText', { text }); }

    // Types over a field and leaves the focus there, without confirming.
    async typeOver(key, text) {
        await this.run(`(() => { const field = ${this.field(...key)};
            field.scrollIntoView({ block: 'center' }); field.focus(); field.select(); })()`);
        await this.keys(text);
    }

    // Delays the answers to a path, or fails them while `down` is set.
    slow(path, delay) {
        return this.run(`(() => {
            window.realFetch ||= window.fetch;
            window.fetch = async (url, options) => {
                if (url === '/api/manifest${path}') {
                    await new Promise(resolve => setTimeout(resolve, ${delay}));
                    if (window.down) throw new TypeError('down');
                }
                return window.realFetch(url, options);
            }; })()`);
    }

    async discard() {
        await this.slow('/draft', 0);
        await this.click('#discard-draft');
        await this.until('document.querySelector("#discard-draft").hidden', 'the draft to go');
    }

    async preview() {
        await this.until('!document.querySelector("#preview").disabled');
        await this.click('#preview');
        await this.until('!document.querySelector("#changes").hidden', 'the preview');
        return this.text('#changes');
    }
}

const REPLICAS = ['deployments', 'system-disk', 'replicas'];
let port, engine, page, program, download;

const runExample = () => python('-m', 'PyOrchestrate.cli', 'run', '-f', 'orchestrator.yaml',
    '--agents', 'agents');

before(async () => {
    const [gateway, web, codePort, codeWeb] = await Promise.all([1, 2, 3, 4].map(freePort));
    port = await freePort();
    const example = path.join(ROOT, 'examples', 'yaml_manifest');
    for (const name of fs.readdirSync(example)) {
        if (/\.(py|yaml)$/.test(name)) fs.copyFileSync(path.join(example, name), path.join(folder, name));
    }
    const file = path.join(folder, 'orchestrator.yaml');
    fs.writeFileSync(file, fs.readFileSync(file, 'utf8')
        .replace('port: 5555', `port: ${port}`).replace('port: 8001', `port: ${gateway}`));
    fs.writeFileSync(path.join(folder, 'program.py'), PROGRAM);
    engine = runExample();
    python('program.py', String(codePort));
    for (const [http, commands] of [[web, port], [codeWeb, codePort]]) {
        python('-m', 'PyOrchestrate.web_interface.server', '--allow-control',
            '--port', String(http), '--socket', `tcp://127.0.0.1:${commands}`);
    }
    const profile = path.join(folder, 'chrome');
    start(CHROME, ['--headless=new', '--remote-debugging-port=0', '--no-first-run',
        `--user-data-dir=${profile}`, 'about:blank']);
    const debug = await until(() =>
        fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0], 'Chrome');
    for (const http of [web, codeWeb]) {
        await until(async () => (await fetch(`http://127.0.0.1:${http}/api/manifest`)).ok, 'the web server');
    }
    page = await Page.open(debug, `http://127.0.0.1:${web}/manifest`);
    program = await Page.open(debug, `http://127.0.0.1:${codeWeb}/manifest`);
});

after(async () => {
    for (const child of running.reverse()) child.kill('SIGTERM');
    await Promise.race([Promise.all(running.map(child => child.ended)), sleep(10000)]);
    fs.rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
});

test('an edit is previewed before it can be applied', async () => {
    assert.equal(await page.disabled('#apply'), true);
    await page.fill(REPLICAS, '2');
    await page.until('document.querySelector("#yaml").value.includes("replicas: 2")');
    assert.match(await page.yaml(), /min_free_percent: 10\.0/);
    assert.equal(await page.disabled('#apply'), true);
    assert.equal(await page.preview(), 'update deployment system-disk\nreplicas 1 -> 2');
    assert.equal(await page.disabled('#apply'), false);
    await page.fill(['deployments', 'system-disk', 'config', 'execution_interval'], '7');
    await page.until('document.querySelector("#yaml").value.includes("execution_interval: 7.0")');
    assert.equal(await page.disabled('#apply'), true);
    await page.discard();
});

test('without a draft the page follows the orchestrator', async () => {
    cli(port, 'scale', 'system-disk', '2');
    await page.until(`${page.field(...REPLICAS)}.value === '2'`);
    assert.equal(await page.visible('#changed-elsewhere'), false);
    cli(port, 'scale', 'system-disk', '1');
    await page.until(`${page.field(...REPLICAS)}.value === '1'`);
});

test('a draft survives a change made elsewhere', async () => {
    await page.fill(REPLICAS, '2');
    await page.preview();
    cli(port, 'scale', 'system-disk', '3');
    await page.until('!document.querySelector("#changed-elsewhere").hidden');
    assert.equal(await page.text('#elsewhere-list'), 'deployments.system-disk.replicas: 1 → 3');
    assert.match(await page.yaml(), /replicas: 2/);
    assert.equal(await page.disabled('#apply'), true);
    assert.match(await page.preview(), /replicas 3 -> 2/);
    assert.equal(await page.disabled('#apply'), false);
    await page.discard();
    assert.equal(await page.run(`${page.field(...REPLICAS)}.value`), '3');
});

test('a value being typed is not overwritten', async () => {
    await page.run(`${page.field(...REPLICAS)}.focus()`);
    await page.run(`${page.field(...REPLICAS)}.value = '27'`);
    cli(port, 'scale', 'system-disk', '1');
    await page.until('!document.querySelector("#changed-elsewhere").hidden');
    assert.equal(await page.run(`${page.field(...REPLICAS)}.value`), '27');
    await page.fill(REPLICAS, '2');
    await page.until('document.querySelector("#yaml").value.includes("replicas: 2")');
    assert.match(await page.preview(), /replicas 1 -> 2/);
    await page.discard();
});

test('removals need a confirmation', async () => {
    await page.click('[aria-label="Remove Route /disk/temp"]');
    await page.until('!document.querySelector("#yaml").value.includes("/disk/temp")');
    assert.match(await page.preview(), /delete route \/disk\/temp/);
    assert.equal(await page.disabled('#apply'), true);
    await page.click('#confirm-removals');
    assert.equal(await page.disabled('#apply'), false);
    await page.discard();
});

test('invalid YAML keeps the text and turns the form off', async () => {
    const yaml = await page.yaml();
    const broken = yaml.replace('version: 1', 'version: 1\nversion: 1');
    await page.write(broken);
    await page.until('!document.querySelector("#draft-error").hidden');
    assert.match(await page.text('#draft-error'), /^line 2, column 1/);
    assert.equal(await page.disabled('#form'), true);
    assert.equal(await page.disabled('#preview'), true);
    assert.equal(await page.yaml(), broken);
    await page.write(yaml);
    await page.until('!document.querySelector("#form").disabled');
    assert.equal(await page.visible('#discard-draft'), false);
});

test('a resource can be added and a reference replaced by a value', async () => {
    await page.click('[aria-label="Use a value for system-disk min_free_percent"]');
    await page.until(page.field('deployments', 'system-disk', 'config', 'min_free_percent'));
    await page.run(`(() => { const add = [...document.querySelectorAll('.add')]
        .find(item => item.innerText.includes('Add Deployment'));
        add.querySelector('input').value = 'extra'; add.querySelector('button').click(); })()`);
    await page.until('document.querySelector("#deployment-extra")');
    const changes = await page.preview();
    assert.match(changes, /create deployment extra/);
    assert.match(changes, /update deployment system-disk\nconfig source changed/);
    await page.discard();
});

const ADD_MAP = ['add', 'Add ConfigMap'];

test('a button pressed right after an edit does its work', async () => {
    await page.typeOver(REPLICAS, '2');
    await page.press('#preview');
    await page.until('document.querySelector("#changes").innerText.includes("replicas 1 -> 2")');
    await page.typeOver(REPLICAS, '1');
    await page.press('[aria-label="Remove Route /disk/temp"]');
    await page.until('!document.querySelector("#yaml").value.includes("/disk/temp")');
    await page.discard();
});

test('text in a form to add something is never lost', async () => {
    await page.typeOver([...ADD_MAP, 0], 'colors');
    cli(port, 'scale', 'system-disk', '2');
    await page.until(`${page.field(...REPLICAS)}.value === '2'`);
    cli(port, 'scale', 'system-disk', '1');
    await page.until(`${page.field(...REPLICAS)}.value === '1'`);
    await page.keys('-2');
    assert.equal(await page.run(`${page.field(...ADD_MAP, 0)}.value`), 'colors-2');
    await page.run(`${page.field(...ADD_MAP, 0)}.value = ''`);
});

test('a new value is stored as it was typed', async () => {
    const add = async (name, value) => {
        await page.typeOver([...ADD_MAP, 0], name);
        await page.typeOver([...ADD_MAP, 1], 'key');
        await page.typeOver([...ADD_MAP, 2], value);
        await page.run(`${page.field(...ADD_MAP, 2)}.closest('.add').querySelector('button').click()`);
        await page.until(`document.querySelector('#configmap-${name}')`);
        return page.run(`JSON.stringify(draft.view.configMaps[${JSON.stringify(name)}].key)`);
    };
    assert.equal(await add('color', '#ff0000'), '{"string":"#ff0000"}');
    assert.equal(await add('note', 'note: x # y'), '{"string":"note: x # y"}');
    assert.equal(await add('ratio', '2.5'), '{"text":"2.5"}');
    assert.equal(await add('sizes', '[1, 2.0]'), '{"text":"[1, 2.0]"}');
    assert.equal(await page.run(`${page.field(...ADD_MAP, 0)}.value`), '');
    // The same name again would replace what is there.
    await page.typeOver([...ADD_MAP, 0], 'color');
    await page.typeOver([...ADD_MAP, 1], 'key');
    await page.typeOver([...ADD_MAP, 2], 'red');
    await page.run(`${page.field(...ADD_MAP, 2)}.closest('.add').querySelector('button').click()`);
    assert.match(await page.run(`${page.field(...ADD_MAP, 0)}.validationMessage`), /already/);
    assert.match(await page.yaml(), /#ff0000/);
    await page.discard();
    await page.run(`document.querySelectorAll('.add input').forEach(item => { item.value = ''; })`);
});

test('quick edits build on each other', async () => {
    await page.slow('/draft', 300);
    await page.run(`(() => {
        document.querySelector('[aria-label="Remove Route /disk/system"]').click();
        document.querySelector('[aria-label="Remove Route /disk/temp"]').click(); })()`);
    await page.until('!/disk.(system|temp)\\n/.test(document.querySelector("#yaml").value)');
    await page.discard();
});

test('typing in the YAML view is not overwritten by an earlier edit', async () => {
    await page.slow('/draft', 500);
    await page.fill(REPLICAS, '2');
    await page.click('#show-yaml');
    assert.equal(await page.run('document.querySelector("#yaml").readOnly'), true);
    await page.until('!document.querySelector("#yaml").readOnly');
    assert.match(await page.yaml(), /replicas: 2/);
    await page.click('#show-form');
    await page.discard();
});

test('a draft that could not be checked is checked again', async () => {
    const yaml = await page.yaml();
    await page.slow('/draft', 0);
    await page.run('window.down = true');
    await page.write(yaml.replace('maxWorkers: 3', 'maxWorkers: 4'));
    await page.until('!document.querySelector("#draft-error").hidden');
    await page.run('window.down = false');
    await page.until('document.querySelector("#draft-error").hidden && !document.querySelector("#preview").disabled');
    await page.discard();
});

test('a refused value stays where it was typed', async () => {
    const limit = ['deployments', 'system-disk', 'config', 'limit'];
    await page.fill(limit, '[1, 2');
    await page.until('!document.querySelector("#draft-error").hidden');
    await page.fill(REPLICAS, '2');
    await page.until('document.querySelector("#yaml").value.includes("replicas: 2")');
    assert.equal(await page.run(`${page.field(...limit)}.value`), '[1, 2');
    assert.equal(await page.visible('#draft-error'), true);
    assert.equal(await page.disabled('#preview'), true);
    await page.discard();
    assert.equal(await page.run(`${page.field(...limit)}.value`), '');
});

test('a value set back to the original leaves no draft and no notice', async () => {
    await page.typeOver(REPLICAS, '27');
    cli(port, 'scale', 'system-disk', '2');
    await page.until('!document.querySelector("#changed-elsewhere").hidden');
    await page.run(`(() => { const field = ${page.field(...REPLICAS)};
        field.value = field.dataset.initial; field.blur(); })()`);
    await page.until('document.querySelector("#changed-elsewhere").hidden');
    assert.equal(await page.run(`${page.field(...REPLICAS)}.value`), '2');
    cli(port, 'scale', 'system-disk', '1');
    await page.until(`${page.field(...REPLICAS)}.value === '1'`);
    const limit = ['deployments', 'system-disk', 'config', 'limit'];
    await page.fill(limit, '3');
    await page.until('document.querySelector("#yaml").value.includes("limit: 3")');
    await page.fill(limit, '');
    await page.until('document.querySelector("#discard-draft").hidden');
});

test('odd content does not stop the page', async () => {
    const yaml = await page.yaml();
    await page.write(yaml.replace('- status', '-').replace('agent: DiskMonitor', 'agent: constructor'));
    await page.until('draft && draft.view');
    await page.fill(['orchestrator', 'maxWorkers'], '4');
    await page.until('document.querySelector("#yaml").value.includes("maxWorkers: 4")');
    cli(port, 'scale', 'system-disk', '2');
    await page.until('!document.querySelector("#changed-elsewhere").hidden');
    cli(port, 'scale', 'system-disk', '1');
    await page.until('live.view.deployments["system-disk"].replicas === 1');
    await page.discard();
});

test('applying rolls the replicas out and can be reverted', async () => {
    await page.fill(['configMaps', 'disk-defaults', 'min_free_percent'], '12');
    await page.fill(REPLICAS, '2');
    await page.until('/min_free_percent: 12\\.0[^]*replicas: 2/.test(document.querySelector("#yaml").value)');
    assert.match(await page.preview(), /update configMap disk-defaults/);
    await page.click('#apply');
    await page.until('!document.querySelector("#applied").hidden');
    // Until the new state is read, an edit would start from the one before.
    await page.until('live.view.deployments["system-disk"].replicas === 2');
    assert.equal(await page.disabled('#form'), false);
    await page.until('document.querySelector("#rollout").innerText.includes("2/2")', 'the rollout');
    assert.equal(await page.visible('#discard-draft'), false);
    assert.equal(await page.visible('#changed-elsewhere'), false);
    await page.click('#load-previous');
    await page.until('document.querySelector("#yaml").value.includes("min_free_percent: 10.0")');
    assert.match(await page.preview(), /replicas 2 -> 1/);
    await page.discard();
});

test('an orchestrator that stops and starts again is noticed', async () => {
    engine.kill('SIGTERM');
    await engine.ended;
    await page.until('!document.querySelector("#offline").hidden');
    assert.match(await page.text('#offline'), /last known state/);
    engine = runExample();
    await page.until(`document.querySelector("#offline").hidden
        && ${page.field(...REPLICAS)}.value === '1'`, 'the new state');
    assert.match(await page.text('#summary'), /^Generation 1,/);
});

test('what only code can set is shown as text and never lost', async () => {
    const form = await program.text('#form');
    assert.match(form, /output_dir\s+"\/data"\s+set in code/);
    assert.match(await program.text('#jobs'), /nightly\s+running\s+read only/);
    assert.equal(await program.run('document.querySelectorAll("img").length'), 0);
    assert.equal(await program.run(
        `${program.field('configMaps', 'shared', 'title')}.value`), '<img src=x onerror=alert(1)>');
    assert.ok(!(await program.run('document.documentElement.outerHTML')).includes('default-secret'));
    const text = await program.run(`new Promise(resolve => {
        const create = URL.createObjectURL;
        URL.createObjectURL = blob => { blob.text().then(resolve); return create.call(URL, blob); };
        document.querySelector('#download').click();
    })`);
    assert.ok(text.startsWith('# Not in this file, set in code:\n'), text);
    assert.match(text, /#   "deployments\.reporter\.config\.output_dir"\n/);
    assert.match(text, /#   "jobs\.nightly"\n/);
});

test('no page raised an error, a dialog or a policy violation', () => {
    for (const item of [page, program]) {
        assert.deepEqual(item.dialogs, []);
        assert.deepEqual(item.errors, []);
    }
});
