// The page of the running configuration.
//
// The draft is YAML text. Numbers never travel as JSON numbers, because
// JavaScript would turn 10.0 into 10: the form sends single edits, with the value
// as text, and the server returns the new YAML and its view.
'use strict';

const POLL = 2000;
const $ = id => document.getElementById(id);

let live = null;        // last answer of GET /api/manifest
let draft = null;       // {yaml, view, error, unchecked}, or null when nothing was edited
let previewed = null;   // {yaml, instance, generation, changes} of the last preview
let previous = null;    // the YAML replaced by the last apply
let token = null;       // kept in memory only
let busy = false;       // a preview or an apply is in progress
let epoch = 0;          // answers asked before an apply ended are out of date
let polling = false;
let stale = false;      // the form shows an older state than `live`
let pressed = false;    // the pointer is down: nothing may move under it
let edits = Promise.resolve();
let editing = 0;        // edits sent and not answered yet
let checking = null;
let elsewhere = [];
const overriding = new Set();  // fields set in code the user wants to replace
const refused = new Map();     // key of a field -> {value, detail} the server refused

// ---------------------------------------------------------------- elements

function h(tag, attributes = {}, ...children) {
    const element = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes)) {
        if (name.startsWith('on')) element.addEventListener(name.slice(2), value);
        else if (value === true) element.setAttribute(name, '');
        else if (value !== false && value != null) element.setAttribute(name, value);
    }
    element.append(...children.filter(child => child != null));
    return element;
}

function show(id, visible, text) {
    $(id).hidden = !visible;
    if (text !== undefined) $(id).textContent = text;
}

const has = (object, key) => Object.prototype.hasOwnProperty.call(object || {}, key);

// ---------------------------------------------------------------- requests

async function api(path, body) {
    const headers = {};
    if (token && /[^\x21-\x7e]/.test(token)) {  // Not a valid header, so never sent.
        return { ok: false, status: 401, data: {}, detail: 'Invalid authentication token' };
    }
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body) headers['Content-Type'] = 'application/json';
    try {
        const response = await fetch(`/api/manifest${path}`, {
            method: body ? 'POST' : 'GET',
            headers,
            body: body && JSON.stringify(body),
            cache: 'no-store',
        });
        const data = await response.json();
        const detail = typeof data.detail === 'string' ? data.detail : 'Request refused';
        return { ok: response.ok, status: response.status, data, detail };
    } catch {
        return { ok: false, status: 0, data: {}, detail: 'The web server does not answer' };
    }
}

async function refresh() {
    if (polling || busy || document.hidden) return;
    await read();
}

async function read() {
    polling = true;
    const asked = epoch;
    const answer = await api('');
    polling = false;
    if (asked !== epoch) return;
    const locked = answer.status === 401
        || (answer.status === 403 && answer.detail === 'Not authenticated');
    show('token-form', locked);
    if (locked && token) {
        $('token-label').textContent = 'The server does not accept this token.';
    }
    show('offline', !answer.ok && !locked, live && answer.status !== 501
        ? `${answer.detail}. This is the last known state.` : answer.detail);
    if (!answer.ok) return;
    receive(answer.data);
    if (draft && draft.unchecked) checkText(draft.yaml);
}

function receive(state) {
    const old = live;
    live = state;
    const same = old && old.instance === state.instance
        && old.generation === state.generation;
    if (same) {
        renderStatus();
        return;
    }
    previewed = null;
    if (!old || !isEditing()) {
        render();
        return;
    }
    const differences = compare(old.view, state.view);
    if (old.instance !== state.instance) differences.unshift('The orchestrator was started again');
    if (draft && draft.view && !editing && !refused.size
        && !compare(draft.view, state.view).length) {
        draft = null;  // What the draft asked for is running.
        elsewhere = [];
        render();
        return;
    }
    elsewhere.push(...(differences.length ? differences : ['Settings made in code']));
    stale = !draft;
    renderNotices();
    renderStatus();
}

async function loop() {
    try {
        await refresh();
    } finally {
        setTimeout(loop, POLL);
    }
}

// ---------------------------------------------------------------- draft

const yamlText = () => (draft ? draft.yaml : live.yaml);
const view = () => (draft && draft.view) || live.view;

function pendingField() {
    const element = document.activeElement;
    return element && $('form').contains(element) && has(element.dataset, 'initial')
        && element.value !== element.dataset.initial ? element : null;
}

const isEditing = () => draft !== null || editing > 0 || refused.size > 0
    || pendingField() !== null;

// Text that YAML reads as something else than a string, and is meant to be.
const isData = text =>
    /^(-?\d+(\.\d+)?([eE][+-]?\d+)?|true|false|null|\[[^]*\]|\{[^]*\})$/.test(text.trim());

function setDraft(yaml, result, error = null, unchecked = false) {
    draft = !error && yaml === live.yaml ? null : { yaml, view: result, error, unchecked };
    if (!draft) elsewhere = [];
    show('applied', false);
    show('apply-error', false);
}

// One at a time and in order. `build` gets the view the previous edit left, because
// the one the user saw may have moved on: positions and lists would be wrong.
// Resolves to whether the edit was accepted.
function edit(build, field) {
    const key = field && field.dataset.key;
    const value = field && field.value;
    if (field && has(field.dataset, 'initial')) field.dataset.initial = value;  // Sent.
    editing += 1;
    renderActions();
    const result = edits.then(async () => {
        try {
            const changes = build(view());
            if (!changes.length) return true;
            const answer = await api('/draft', { yaml: yamlText(), edits: changes });
            if (!answer.ok) {
                // Without a field there is nothing to correct, only something to repeat.
                if (key) refused.set(key, { value, detail: answer.detail });
                show('draft-error', true, answer.detail);
                if (key) renderForm();
                return false;
            }
            refused.delete(key);
            setDraft(answer.data.yaml, answer.data.view);
            // Back where it started, whatever the way the YAML is written.
            if (draft && !compare(live.view, draft.view).length) setDraft(live.yaml, null);
            return true;
        } catch (error) {
            show('draft-error', true, `This edit cannot be made here: ${error.message}`);
            return false;
        }
    }).then(accepted => {
        editing -= 1;
        if (accepted) render();
        else renderActions();
        return accepted;
    });
    edits = result.catch(() => false);  // The next edit must run anyway.
    return edits;
}

const setText = (path, text) => ({ op: 'set', path, text });
const setString = (path, string) => ({ op: 'set', path, string });
const remove = path => ({ op: 'remove', path });

async function checkText(yaml) {
    draft.unchecked = false;
    const answer = await api('/draft', { yaml });
    if (!draft || draft.yaml !== yaml) return;  // Typed further meanwhile.
    // Only a 4xx is about the text. After any other failure it is checked again.
    const unchecked = !answer.ok && ![400, 422].includes(answer.status);
    setDraft(yaml, answer.ok ? answer.data.view : null, answer.ok ? null : answer.detail,
        unchecked);
    render();
}

function typed() {
    const yaml = $('yaml').value;
    clearTimeout(checking);
    draft = { yaml, view: null, error: null };
    renderActions();
    checking = setTimeout(() => checkText(yaml), 400);
}

async function discard() {
    await edits;  // Leaving a field to press the button may have sent one.
    draft = null;
    previewed = null;
    elsewhere = [];
    overriding.clear();
    refused.clear();
    show('apply-error', false);
    render();
}

// ---------------------------------------------------------------- differences

// Quoted when it would pass for a value of another type.
const quoted = text => (isData(text) ? JSON.stringify(text) : text);

function flatten(value, path = '', found = new Map()) {
    if (typeof value === 'string') found.set(path, quoted(value));
    else if (Array.isArray(value)) {
        if (value.every(item => typeof item !== 'object')) found.set(path, value.join(', '));
        else value.forEach((item, index) =>
            flatten(item, `${path}.${(item && item.path) || index}`, found));
    } else if (value && typeof value === 'object') {
        if (typeof value.text === 'string') found.set(path, value.text);
        else if (typeof value.string === 'string') found.set(path, quoted(value.string));
        else {
            if (path && !Object.keys(value).length) found.set(path, 'empty');
            for (const [key, item] of Object.entries(value)) {
                flatten(item, path ? `${path}.${key}` : key, found);
            }
        }
    } else found.set(path, String(value));
    return found;
}

function compare(before, after) {
    const old = flatten(before);
    const now = flatten(after);
    const lines = [];
    for (const [path, value] of now) {
        if (!old.has(path)) lines.push(`${path}: added, ${value}`);
        else if (old.get(path) !== value) lines.push(`${path}: ${old.get(path)} → ${value}`);
    }
    for (const path of old.keys()) if (!now.has(path)) lines.push(`${path}: removed`);
    return lines;
}

// ---------------------------------------------------------------- form fields

// `kind` is the type the agent declares, or null when it is not known.
function edited(path, kind, current, value) {
    if (kind === 'string' || (kind !== 'float' && kind !== 'integer' && current
        && has(current, 'string')) || !isData(value)) {
        // As YAML, `#ff0000` would be empty and `a: b` a mapping. An open bracket is
        // more likely a list to finish than a text.
        return !kind || kind === 'string' || !/^\s*[[{]/.test(value)
            ? setString(path, value) : setText(path, value);
    }
    const wasFloat = kind === 'float'
        || (!kind && current && /^-?\d+(\.\d+|[eE])/.test(current.text));
    return setText(path, wasFloat && /^-?\d+$/.test(value.trim()) ? `${value.trim()}.0` : value);
}

function input(path, value, label, changed, options = {}) {
    // An <input> would drop the line breaks.
    const element = h(value.includes('\n') ? 'textarea' : 'input', {
        'aria-label': label,
        'data-key': JSON.stringify(path),
        'data-initial': value,
        autocomplete: 'off',
        spellcheck: 'false',
        ...options,
        onchange: () => changed(element.value, element),
        onfocusout: () => setTimeout(() => {
            if (!stale || isEditing()) return;
            elsewhere = [];
            render();
        }),
    });
    element.value = value;
    return element;
}

function select(path, value, label, choices, changed) {
    const known = choices.some(([choice]) => choice === value);
    const element = h('select', {
        'aria-label': label, 'data-key': JSON.stringify(path),
        onchange: () => changed(element.value, element),
    }, ...(known ? choices : [[value, value], ...choices])
        .map(([choice, text]) => h('option', { value: choice }, text)));
    element.value = value;
    return element;
}

function valueField(path, kind, current, label) {
    const value = current ? (has(current, 'string') ? current.string : current.text) : '';
    const save = (next, element) => edit(() => [
        next === '' && !(current && !kind) ? remove(path) : edited(path, kind, current, next),
    ], element);
    if (kind === 'boolean' && (!current || ['true', 'false'].includes(current.text))) {
        return select(path, value, label,
            [['', 'class default'], ['true', 'true'], ['false', 'false']], save);
    }
    return input(path, value, label, (next, element) => {
        if (next === '' && !current) {
            refused.delete(element.dataset.key);
            element.removeAttribute('aria-invalid');
            renderNotices();
            renderActions();
            return;
        }
        save(next, element);
    }, { placeholder: current ? 'empty' : 'class default' });
}

const row = (label, control, ...more) => h('div', { class: 'row', role: 'group' },
    h('span', { class: 'label' }, label), control, h('span', { class: 'more' }, ...more));

const linkButton = (text, action, label) =>
    h('button', { type: 'button', class: 'link', 'aria-label': label, onclick: action }, text);

const resource = (id, name, head, ...rows) => h('div', { class: 'resource', id },
    h('div', { class: 'resource-head' }, h('h3', {}, name), ...head), ...rows);

const section = (title, ...children) => h('section', {}, h('h2', {}, title), ...children);

// `taken` returns the names in use: the same one again would replace the resource.
function adder(label, scope, fields, taken, action) {
    fields.forEach((field, index) => {
        field.dataset.key = JSON.stringify(['add', label, ...scope, index]);
        field.dataset.added = '';
        field.addEventListener('input', () => field.setCustomValidity(''));
    });
    return h('div', { class: 'add' }, ...fields,
        h('button', { type: 'button', onclick: async () => {
            const values = fields.map(field => field.value.trim());
            const empty = fields.find((_, index) => !values[index]);
            if (empty) {
                empty.focus();
                return;
            }
            if (taken(view()).includes(values[0])) {
                fields[0].setCustomValidity(`${values[0]} already exists`);
                fields[0].reportValidity();
                return;
            }
            const keys = fields.map(field => field.dataset.key);
            fields.forEach(field => { if (field.tagName === 'INPUT') field.value = ''; });
            if (await edit(document_ => action(document_, ...values))) return;
            keys.forEach((key, index) => {
                const field = find(key);
                if (field) field.value = values[index];
            });
        } }, label));
}

const find = key => [...$('form').querySelectorAll('[data-key]')]
    .find(element => element.dataset.key === key);

// A new value has no type yet: the choice follows the text until the user makes it.
function typedValue(name) {
    const value = blank('Value', name);
    const type = h('select', { 'aria-label': 'Read the value as' },
        h('option', { value: 'text' }, 'as text'),
        h('option', { value: 'data' }, 'as number, list or YAML'));
    value.addEventListener('input', () => {
        if (!type.dataset.chosen) type.value = isData(value.value) ? 'data' : 'text';
    });
    type.addEventListener('change', () => { type.dataset.chosen = 'yes'; });
    return [value, type];
}

const newValue = (path, value, type) =>
    (type === 'data' ? setText(path, value) : setString(path, value));

const blank = (label, name = label) =>
    h('input', { 'aria-label': name, placeholder: label, autocomplete: 'off' });
const pick = (label, names) => h('select', { 'aria-label': label },
    ...names.map(name => h('option', { value: name }, name)));

const inCode = (...path) => live.code_only.filter(item =>
    path.every((part, index) => item.path[index] === part));

// ---------------------------------------------------------------- form sections

function configMaps(document) {
    const maps = document.configMaps || {};
    return section('ConfigMaps',
        ...Object.entries(maps).map(([name, values]) => {
            const path = ['configMaps', name];
            return resource(`configmap-${name}`, name,
                [linkButton('Remove', () => edit(() => [remove(path)]),
                    `Remove ConfigMap ${name}`)],
                ...Object.entries(values).map(([key, value]) => row(key,
                    valueField([...path, key], null, value, `${name} ${key}`),
                    linkButton('Remove', () => edit(() => [remove([...path, key])]),
                        `Remove ${key} from ${name}`))),
                adder('Add value', [name], [blank('Key'), ...typedValue()],
                    now => Object.keys((now.configMaps || {})[name] || {}),
                    (_, key, value, type) => [newValue([...path, key], value, type)]));
        }),
        adder('Add ConfigMap', [], [blank('Name', 'New ConfigMap name'),
            blank('First key', 'New ConfigMap first key'),
            ...typedValue('New ConfigMap value')],
            now => Object.keys(now.configMaps || {}),
            (_, name, key, value, type) => [newValue(['configMaps', name, key], value, type)]));
}

function configField(name, item, field, kind, document) {
    const base = ['deployments', name];
    const path = [...base, 'config', field];
    const label = `${name} ${field}`;
    const reference = (item.configRefs || {})[field];
    const value = (item.config || {})[field];
    if (reference) {
        const key = reference.key || field;
        const source = ((document.configMaps || {})[reference.configMap] || {})[key];
        return row(field, h('span', {}, `← ${reference.configMap}`, key === field ? null
            : h('code', {}, ` ${key}`)),
            source && linkButton('Use a value instead', () => edit(() => [
                remove([...base, 'configRefs', field]), { op: 'set', path, ...source },
            ]), `Use a value for ${label}`));
    }
    const [code] = value ? [] : inCode(...path);
    const id = JSON.stringify(path);
    if (code && !overriding.has(id)) {
        return row(field, code.text === null ? h('span', { class: 'quiet' }, 'not shown')
            : h('code', {}, code.text),
        h('span', { class: 'quiet' }, 'set in code '),
        kind && linkButton('Use a value instead', () => {
            overriding.add(id);
            render();
            find(id).focus();
        }, `Use a value for ${label}`));
    }
    const sources = Object.entries(document.configMaps || {}).flatMap(([map, values]) =>
        Object.keys(values).map(key => [JSON.stringify([map, key]), `${map}.${key}`]));
    const link = kind && sources.length ? select([...base, 'configRefs', field], '',
        `ConfigMap for ${label}`, [['', 'Take from a ConfigMap'], ...sources], choice => {
            if (!choice) return;
            const [map, key] = JSON.parse(choice);
            const target = [...base, 'configRefs', field];
            edit(now => [
                ...(has(now.deployments[name].config, field) ? [remove(path)] : []),
                setString([...target, 'configMap'], map),
                ...(key === field ? [] : [setString([...target, 'key'], key)]),
            ]);
        }) : null;
    return row(field, valueField(path, kind, value, label), code
        ? linkButton('Keep the one set in code', () => {
            overriding.delete(id);
            refused.delete(id);
            render();
        }, `Keep the value of ${label}`) : link);
}

function removeRoutes(document, unwanted) {
    const routes = (document.gateway || {}).routes || [];
    const indexes = routes.map((_, index) => index).filter(index => unwanted(routes[index]));
    // Without any Route left the section is not valid; those made in code stay.
    if (indexes.length && indexes.length === routes.length && inCode('gateway', 'routes').length) {
        return [remove(['gateway'])];
    }
    return indexes.reverse().map(index => remove(['gateway', 'routes', index]));
}

// Users first: a Service without its Deployment would make the draft invalid.
function removeServices(document, names) {
    return [
        ...removeRoutes(document, route => names.includes(route.service)),
        ...names.map(name => remove(['services', name])),
    ];
}

const agentOf = name => (has(live.agents, name) ? live.agents[name]
    : { config: {}, capabilities: {} });

// Anything else than a number is sent as text, for the server to name the problem.
const number = (path, value) =>
    (isData(value) ? setText(path, value) : setString(path, value));

function deployments(document) {
    const names = Object.keys(live.agents);
    return section('Deployments',
        ...Object.entries(document.deployments || {}).map(([name, item]) => {
            const path = ['deployments', name];
            const code = inCode(...path, 'config').map(entry => entry.path[3]);
            // An entry for the whole Config: no field of it can take a value.
            const whole = code.includes(undefined);
            const kinds = whole ? {} : agentOf(item.agent).config;
            const fields = new Set([
                ...Object.keys(item.configRefs || {}), ...Object.keys(item.config || {}),
                ...Object.keys(kinds), ...code.filter(field => field !== undefined),
            ]);
            const changeAgent = agent => edit(now => [setString([...path, 'agent'], agent),
                ...['config', 'configRefs'].flatMap(part =>
                    Object.keys(now.deployments[name][part] || {})
                        .filter(field => !has(agentOf(agent).config, field))
                        .map(field => remove([...path, part, field])))]);
            return resource(`deployment-${name}`, name, [
                h('span', { 'data-ready': name }),
                linkButton('Remove', () => edit(now => [
                    ...removeServices(now, Object.entries(now.services || {})
                        .filter(([, service]) => service.workload === name)
                        .map(([service]) => service)),
                    remove(path),
                ]), `Remove Deployment ${name}`),
            ],
            row('Agent', select([...path, 'agent'], String(item.agent), `${name} agent`,
                names.map(agent => [agent, agent]), changeAgent)),
            row('Replicas', input([...path, 'replicas'], String(item.replicas), `${name} replicas`,
                (value, element) => edit(() => [number([...path, 'replicas'], value)], element),
                { inputmode: 'numeric', 'data-replicas': name })),
            ...[...fields].map(field =>
                configField(name, item, field, kinds[field] || null, document)),
            whole ? row('Other fields', h('span', { class: 'quiet' },
                'set in code, or the defaults of the class')) : null,
            inCode(...path, 'plugin').length
                ? row('Plugin', h('span', { class: 'quiet' }, 'set in code')) : null);
        }),
        names.length ? adder('Add Deployment', [], [blank('Name', 'New Deployment name'),
            pick('Agent', names)],
            now => Object.keys(now.deployments || {}),
            (_, name, agent) => [
                setString(['deployments', name, 'agent'], agent),
                setText(['deployments', name, 'replicas'], '1'),
            ]) : h('p', { class: 'quiet' }, 'No agent class is available to add a Deployment.'));
}

function services(document) {
    const workloads = Object.keys(document.deployments || {});
    return section('Services',
        ...Object.entries(document.services || {}).map(([name, item]) => row(name,
            select(['services', name, 'workload'], String(item.workload), `${name} workload`,
                workloads.map(workload => [workload, workload]),
                workload => edit(() => [setString(['services', name, 'workload'], workload)])),
            linkButton('Remove', () => edit(now => removeServices(now, [name])),
                `Remove Service ${name}`))),
        ...inCode('services').map(item => row(item.path[1], h('span', {}, `calls ${item.text}`),
            h('span', { class: 'quiet' }, 'set in code'))),
        workloads.length ? adder('Add Service', [], [blank('Name'), pick('Deployment', workloads)],
            now => Object.keys(now.services || {}),
            (_, name, workload) => [setString(['services', name, 'workload'], workload)]) : null);
}

const routesOf = document => (document.gateway || {}).routes || [];

function route(document, item, index) {
    const path = ['gateway', 'routes', index];
    // Found by its address, because an earlier edit may have moved it.
    const change = build => (now => {
        const position = routesOf(now).findIndex(other => other.path === item.path);
        if (position < 0) throw new Error(`the Route ${item.path} is no longer there`);
        return build(['gateway', 'routes', position], routesOf(now)[position]);
    });
    const services = Object.keys(document.services || {});
    const workload = ((document.services || {})[item.service] || {}).workload;
    const agent = ((document.deployments || {})[workload] || {}).agent;
    const declared = Object.entries(agentOf(agent).capabilities)
        .filter(([, effects]) => !effects).map(([name]) => name);
    const chosen = item.capabilities || [];
    const names = [...new Set([...declared, ...chosen])];
    return resource(`route-${index}`, String(item.path), [
        linkButton('Remove', () => edit(now =>
            removeRoutes(now, other => other.path === item.path)),
            `Remove Route ${item.path}`),
    ],
    row('Path', input([...path, 'path'], String(item.path), `Route ${item.path} path`,
        (value, element) => edit(change(at => [setString([...at, 'path'], value)]), element))),
    row('Service', select([...path, 'service'], String(item.service), `Route ${item.path} service`,
        services.map(name => [name, name]),
        name => edit(change(at => [setString([...at, 'service'], name)])))),
    row('Capabilities', h('span', { class: 'checks' }, ...names.map(name => {
        const box = h('input', {
            type: 'checkbox',
            'data-key': JSON.stringify([...path, 'capabilities', name]),
            onchange: () => {
                const { checked } = box;
                edit(change((at, now) => [{
                    op: 'set', path: [...at, 'capabilities'],
                    strings: names.filter(other =>
                        (other === name ? checked : (now.capabilities || []).includes(other))),
                }]));
            },
        });
        box.checked = chosen.includes(name);
        return h('label', {}, box, ` ${name}`);
    })), chosen.length ? null : 'Pick at least one'));
}

function routes(document) {
    const gateway = document.gateway;
    const list = (gateway || {}).routes || [];
    const names = Object.keys(document.services || {});
    return section('Routes',
        ...list.map((item, index) => route(document, item, index)),
        ...inCode('gateway', 'routes').map(item => row(item.path[2],
            h('span', {}, `calls ${item.text}`), h('span', { class: 'quiet' }, 'set in code'))),
        gateway && names.length ? adder('Add Route', [], [blank('Path'), pick('Service', names)],
            now => routesOf(now).map(item => item.path),
            (now, path, service) => {
                const target = ['gateway', 'routes', routesOf(now).length];
                return [setString([...target, 'path'], path),
                    setString([...target, 'service'], service),
                    { op: 'set', path: [...target, 'capabilities'], strings: [] }];
            }) : null,
        gateway || inCode('gateway', 'routes').length ? null : h('p', { class: 'quiet' },
            'The HTTP gateway is off. Turning it on needs a restart.'));
}

function capacity(document) {
    const path = ['orchestrator', 'maxWorkers'];
    const other = live.code_only.filter(item => item.path[0] === 'orchestrator'
        || (item.path[0] === 'gateway' && item.path[1] !== 'routes'));
    return section('Orchestrator',
        row('Worker slots', input(path, String((document.orchestrator || {}).maxWorkers ?? ''),
            'Worker slots', (value, element) =>
                edit(() => [value === '' ? remove(path) : number(path, value)], element),
            { inputmode: 'numeric' })),
        other.length ? h('p', { class: 'quiet' },
            `Also set in code: ${other.map(item => item.path.join('.')).join(', ')}`) : null);
}

const jobs = () => live.workloads.filter(item => item.workload_type === 'job');

function jobState(item) {
    if (item.result) return item.result;
    if (item.stopping) return 'stopping';
    return item.active || item.starting ? 'running' : 'waiting';
}

// ---------------------------------------------------------------- rendering

function renderForm() {
    const form = $('form');
    const added = [...form.querySelectorAll('[data-added]')]
        .map(element => [element.dataset.key, element.value, element.dataset.chosen]);
    const active = form.contains(document.activeElement) ? document.activeElement : null;
    const kept = active && active.dataset.key && {
        key: active.dataset.key,
        value: pendingField() ? active.value : null,
        selection: active.selectionStart,
    };
    form.disabled = false;  // A disabled field cannot take the focus back.
    const document_ = view();
    form.replaceChildren(
        deployments(document_), configMaps(document_), services(document_),
        routes(document_), capacity(document_),
        h('section', { id: 'jobs' }));
    stale = false;
    for (const [key, value, chosen] of added) {
        const element = find(key);
        if (!element) continue;
        if (element.tagName === 'INPUT' || [...element.options].some(item => item.value === value)) {
            element.value = value;
        }
        if (chosen) element.dataset.chosen = chosen;
    }
    for (const [key, { value }] of refused) {
        const element = find(key);
        if (element) {
            element.value = value;
            element.setAttribute('aria-invalid', 'true');
        } else refused.delete(key);
    }
    const element = kept && find(kept.key);
    if (!element) return;
    element.focus({ preventScroll: true });
    if (kept.value !== null) element.value = kept.value;
    if (kept.selection != null) element.setSelectionRange(kept.selection, kept.selection);
}

function isSettled(item) {
    return item.stopping === 0 && item.available === item.desired_replicas
        && item.instance_revisions.every(entry => entry.revision === item.template_revision);
}

function renderStatus() {
    const count = Object.keys(live.view.deployments || {}).length;
    $('summary').textContent = `Generation ${live.generation}, ${count} `
        + (count === 1 ? 'Deployment' : 'Deployments');
    const workloads = live.workloads.filter(item => item.workload_type === 'deployment');
    $('rollout').replaceChildren(...(workloads.length ? workloads.map(item => {
        const settled = isSettled(item);
        return h('li', {}, item.name, h('span', { class: settled ? 'settled' : 'moving' },
            `${item.available}/${item.desired_replicas}${settled ? '' : ' in progress'}`));
    }) : [h('li', { class: 'quiet' }, 'No Deployment is running.')]));
    for (const element of $('form').querySelectorAll('[data-ready]')) {
        const item = workloads.find(other => other.name === element.dataset.ready);
        element.textContent = item ? `${item.ready} ready` : 'not running yet';
        element.className = item && isSettled(item) ? 'settled' : 'moving';
    }
    const list = $('jobs');
    if (list) {
        list.hidden = !jobs().length;
        list.replaceChildren(h('h2', {}, 'Jobs'), ...jobs().map(item =>
            row(item.name, h('span', {}, jobState(item)), h('span', { class: 'quiet' }, 'read only'))));
    }
    renderActions();
}

function renderNotices() {
    show('changed-elsewhere', elsewhere.length > 0);
    const lines = elsewhere.slice(-20);
    $('elsewhere-list').replaceChildren(...lines.map(line => h('li', {}, line)));
    const [first] = refused.values();
    const detail = (draft && draft.error) || (first && first.detail) || '';
    show('draft-error', detail !== '', detail);
}

const isPreviewed = () => previewed !== null && previewed.yaml === yamlText()
    && previewed.instance === live.instance && previewed.generation === live.generation;

function renderActions() {
    if (!live) return;
    const changes = isPreviewed() ? previewed.changes : null;
    const removals = Boolean(changes) && changes.some(item => item.action === 'delete');
    $('form').disabled = busy || Boolean(draft && !draft.view);
    $('yaml').readOnly = busy || editing > 0;
    $('download').disabled = false;
    $('preview').disabled = busy || !live.can_apply || Boolean(draft && !draft.view)
        || refused.size > 0;
    show('discard-draft', draft !== null || refused.size > 0 || overriding.size > 0);
    $('discard-draft').disabled = busy;
    show('changes', changes !== null);
    $('changes').replaceChildren(...((changes && changes.length) ? changes.map(item =>
        h('li', { class: item.action }, h('strong', {}, `${item.action} ${item.kind} ${item.name}`),
            item.detail ? h('div', { class: 'quiet' }, item.detail) : null))
        : [h('li', {}, 'No changes')]));
    show('confirm-row', removals);
    if (!removals) $('confirm-removals').checked = false;
    $('apply').disabled = busy || !changes || !changes.length
        || (removals && !$('confirm-removals').checked);
    show('load-previous', previous !== null && previous !== yamlText());
    $('draft-state').textContent = !live.can_apply
        ? `Read only. ${live.read_only}`
        : draft ? 'You have a draft. Nothing changes until you apply it.'
            : 'No draft. The page follows the orchestrator.';
}

function render() {
    if (!live) return;
    if (pressed) {  // A click needs its button to be the same when it ends.
        stale = true;
        renderActions();
        return;
    }
    renderForm();
    if ($('yaml').value !== yamlText()) $('yaml').value = yamlText();
    renderNotices();
    renderStatus();
}

function choose(name) {
    show('form', name === 'form');
    show('yaml', name === 'yaml');
    $('show-form').setAttribute('aria-pressed', String(name === 'form'));
    $('show-yaml').setAttribute('aria-pressed', String(name === 'yaml'));
}

// ---------------------------------------------------------------- actions

async function submit(action, body) {
    busy = true;
    show('apply-error', false);
    show('applied', false);
    renderActions();
    const answer = await api(action, body);
    epoch += 1;
    if (action === '/apply' && answer.ok) return answer;  // Busy until it is read back.
    busy = false;
    if (!answer.ok) {
        const moved = answer.status === 409 && answer.detail.startsWith('the generation is');
        show('apply-error', true, moved
            ? `Something else changed the orchestrator (${answer.detail}). Preview again.`
            : answer.status === 504
                ? `${answer.detail}. The page shows the actual state as soon as it answers.`
                : answer.detail);
    }
    return answer;
}

async function preview() {
    await edits;
    if (busy || $('preview').disabled) return;
    const yaml = yamlText();
    const { instance, generation } = live;
    const answer = await submit('/preview', { yaml, expected_generation: generation });
    if (answer.ok) {
        previewed = { yaml, instance, generation, changes: answer.data.changes };
        elsewhere = [];
        $('confirm-removals').checked = false;
        renderNotices();
    }
    renderActions();
    refresh();
}

async function apply() {
    await edits;
    if (busy || !isPreviewed()) return;
    const replaced = live.yaml;
    const answer = await submit('/apply', {
        yaml: previewed.yaml,
        expected_generation: previewed.generation,
        prune: $('confirm-removals').checked,
    });
    if (answer.ok) {
        previous = replaced;
        draft = null;
        elsewhere = [];
        overriding.clear();
        refused.clear();
        show('applied', true);
        // An edit made on the state before the apply would undo it.
        await read();
        busy = false;
    }
    previewed = null;
    renderActions();
    refresh();
}

function download() {
    const missing = [
        ...live.code_only.map(item => item.path),
        ...jobs().map(item => ['jobs', item.name]),
    ];
    // Quoted, because a name may contain a line break.
    const header = missing.length ? '# Not in this file, set in code:\n'
        + missing.map(path => `#   ${JSON.stringify(path.join('.'))}\n`).join('') : '';
    const url = URL.createObjectURL(new Blob([header + yamlText()], { type: 'application/yaml' }));
    const link = h('a', { href: url, download: 'orchestrator.yaml' });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

$('show-form').addEventListener('click', () => choose('form'));
$('show-yaml').addEventListener('click', () => choose('yaml'));
$('yaml').addEventListener('input', typed);
$('preview').addEventListener('click', preview);
$('apply').addEventListener('click', apply);
$('confirm-removals').addEventListener('change', renderActions);
$('discard-draft').addEventListener('click', discard);
$('download').addEventListener('click', download);
$('load-previous').addEventListener('click', () => {
    const yaml = previous;
    draft = { yaml, view: null, error: null };
    checkText(yaml);
});
$('token-form').addEventListener('submit', event => {
    event.preventDefault();
    token = $('token').value;
    $('token').value = '';
    refresh();
});
document.addEventListener('visibilitychange', refresh);
document.addEventListener('pointerdown', () => { pressed = true; }, true);
for (const name of ['pointerup', 'pointercancel', 'blur']) {
    window.addEventListener(name, event => {
        if (name === 'blur' && event.target !== window) return;  // Only a field.
        setTimeout(() => {  // After the click.
            if (!pressed) return;
            pressed = false;
            if (stale) render();
        });
    }, true);
}
choose('form');
loop();
