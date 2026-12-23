// The page of the running configuration.
//
// The draft is YAML text. Numbers never travel as JSON numbers, because
// JavaScript would turn 10.0 into 10: the form sends single edits, with the value
// as text, and the server returns the new YAML and its view.
'use strict';

const POLL = 2000;
const $ = id => document.getElementById(id);

let live = null;        // last answer of GET /api/manifest
let draft = null;       // {yaml, view, error}, or null when nothing was edited
let previewed = null;   // {yaml, instance, generation, changes} of the last preview
let previous = null;    // the YAML replaced by the last apply
let token = null;       // kept in memory only
let busy = false;       // a preview or an apply is in progress
let epoch = 0;          // answers asked before an apply ended are out of date
let polling = false;
let stale = false;      // the form shows an older state than `live`
let edits = Promise.resolve();
let editing = 0;        // edits sent and not answered yet
let checking = null;
let elsewhere = [];
const overriding = new Set();  // fields set in code the user wants to replace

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
    polling = true;
    const asked = epoch;
    const answer = await api('');
    polling = false;
    if (busy || asked !== epoch) return;
    const locked = answer.status === 401
        || (answer.status === 403 && answer.detail === 'Not authenticated');
    show('token-form', locked);
    show('offline', !answer.ok && !locked, live && answer.status !== 501
        ? `${answer.detail}. This is the last known state.` : answer.detail);
    if (answer.ok) receive(answer.data);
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
    if (draft && draft.view && !editing && !compare(draft.view, state.view).length) {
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
    await refresh();
    setTimeout(loop, POLL);
}

// ---------------------------------------------------------------- draft

const yamlText = () => (draft ? draft.yaml : live.yaml);
const view = () => (draft && draft.view) || live.view;

function pendingField() {
    const element = document.activeElement;
    return element && $('form').contains(element) && has(element.dataset, 'initial')
        && element.value !== element.dataset.initial ? element : null;
}

const isEditing = () => draft !== null || editing > 0 || pendingField() !== null;

function setDraft(yaml, result, error = null) {
    draft = !error && yaml === live.yaml ? null : { yaml, view: result, error };
    if (!draft) elsewhere = [];
    show('applied', false);
    show('apply-error', false);
}

// One at a time and in order: each edit starts from the text of the previous one.
function edit(changes, field) {
    const initial = field && field.dataset.initial;
    if (field && has(field.dataset, 'initial')) field.dataset.initial = field.value;  // Sent.
    editing += 1;
    edits = edits.then(async () => {
        const answer = await api('/draft', { yaml: yamlText(), edits: changes });
        editing -= 1;
        if (!answer.ok) {
            if (field) {
                field.setAttribute('aria-invalid', 'true');
                if (initial !== undefined) field.dataset.initial = initial;
            }
            show('draft-error', true, answer.detail);
            return;
        }
        setDraft(answer.data.yaml, answer.data.view);
        render();
    });
    return edits;
}

const setText = (path, text) => ({ op: 'set', path, text });
const setString = (path, string) => ({ op: 'set', path, string });
const remove = path => ({ op: 'remove', path });

async function checkText(yaml) {
    const answer = await api('/draft', { yaml });
    if (!draft || draft.yaml !== yaml) return;  // Typed further meanwhile.
    setDraft(yaml, answer.ok ? answer.data.view : null, answer.ok ? null : answer.detail);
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
    show('apply-error', false);
    render();
}

// ---------------------------------------------------------------- differences

function flatten(value, path = '', found = new Map()) {
    if (Array.isArray(value)) {
        if (value.every(item => typeof item !== 'object')) found.set(path, value.join(', '));
        else value.forEach((item, index) => flatten(item, `${path}.${item.path || index}`, found));
    } else if (value && typeof value === 'object') {
        if (typeof value.text === 'string') found.set(path, value.text);
        else if (typeof value.string === 'string') found.set(path, value.string);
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
        && has(current, 'string'))) return setString(path, value);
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
        onfocusout: () => { if (stale) setTimeout(() => stale && !isEditing() && render()); },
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
    const save = (next, element) => edit([
        next === '' && !(current && !kind) ? remove(path) : edited(path, kind, current, next),
    ], element);
    if (kind === 'boolean' && (!current || ['true', 'false'].includes(current.text))) {
        return select(path, value, label,
            [['', 'class default'], ['true', 'true'], ['false', 'false']], save);
    }
    return input(path, value, label, (next, element) => {
        if (next === '' && !current) return;
        save(next, element);
    }, { placeholder: current ? 'empty' : 'class default' });
}

const row = (label, control, ...more) => h('div', { class: 'row' },
    h('span', { class: 'label' }, label), control, h('span', { class: 'more' }, ...more));

const linkButton = (text, action, label) =>
    h('button', { type: 'button', class: 'link', 'aria-label': label, onclick: action }, text);

const resource = (id, name, head, ...rows) => h('div', { class: 'resource', id },
    h('div', { class: 'resource-head' }, h('h3', {}, name), ...head), ...rows);

const section = (title, ...children) => h('section', {}, h('h2', {}, title), ...children);

function adder(label, fields, action) {
    const form = h('div', { class: 'add' }, ...fields,
        h('button', { type: 'button', onclick: () => {
            const values = fields.map(field => field.value.trim());
            const empty = fields.find((_, index) => !values[index]);
            if (empty) empty.focus();
            else action(...values);
        } }, label));
    return form;
}

const blank = label => h('input', { 'aria-label': label, placeholder: label, autocomplete: 'off' });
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
                [linkButton('Remove', () => edit([remove(path)]), `Remove ConfigMap ${name}`)],
                ...Object.entries(values).map(([key, value]) => row(key,
                    valueField([...path, key], null, value, `${name} ${key}`),
                    linkButton('Remove', () => edit([remove([...path, key])]),
                        `Remove ${key} from ${name}`))),
                adder('Add value', [blank('Key'), blank('Value')],
                    (key, value) => edit([setText([...path, key], value)])));
        }),
        adder('Add ConfigMap', [blank('Name'), blank('First key'), blank('Value')],
            (name, key, value) => edit([setText(['configMaps', name, key], value)])));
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
            source && linkButton('Use a value instead', () => edit([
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
            for (const element of $('form').querySelectorAll('[data-key]')) {
                if (element.dataset.key === id) element.focus();
            }
        }, `Use a value for ${label}`));
    }
    const sources = Object.entries(document.configMaps || {}).flatMap(([map, values]) =>
        Object.keys(values).map(key => [JSON.stringify([map, key]), `${map}.${key}`]));
    const link = kind && sources.length ? select([...base, 'configRefs', field], '',
        `ConfigMap for ${label}`, [['', 'Take from a ConfigMap'], ...sources], choice => {
            if (!choice) return;
            const [map, key] = JSON.parse(choice);
            const target = [...base, 'configRefs', field];
            edit([
                ...(value ? [remove(path)] : []),
                setString([...target, 'configMap'], map),
                ...(key === field ? [] : [setString([...target, 'key'], key)]),
            ]);
        }) : null;
    return row(field, valueField(path, kind, value, label), link);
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

function deployments(document) {
    const names = Object.keys(live.agents);
    return section('Deployments',
        ...Object.entries(document.deployments || {}).map(([name, item]) => {
            const path = ['deployments', name];
            const code = inCode(...path, 'config').map(entry => entry.path[3]);
            // An entry for the whole Config: no field of it can take a value.
            const whole = code.includes(undefined);
            const kinds = whole ? {} : (live.agents[item.agent] || { config: {} }).config;
            const fields = new Set([
                ...Object.keys(item.configRefs || {}), ...Object.keys(item.config || {}),
                ...Object.keys(kinds), ...code.filter(field => field !== undefined),
            ]);
            const changeAgent = agent => {
                const known = (live.agents[agent] || { config: {} }).config;
                edit([setString([...path, 'agent'], agent),
                    ...['config', 'configRefs'].flatMap(part => Object.keys(item[part] || {})
                        .filter(field => !has(known, field))
                        .map(field => remove([...path, part, field])))]);
            };
            const services = Object.entries(document.services || {})
                .filter(([, service]) => service.workload === name).map(([service]) => service);
            return resource(`deployment-${name}`, name, [
                h('span', { 'data-ready': name }),
                linkButton('Remove', () => edit([
                    ...removeServices(document, services), remove(path),
                ]), `Remove Deployment ${name}`),
            ],
            row('Agent', select([...path, 'agent'], String(item.agent), `${name} agent`,
                names.map(agent => [agent, agent]), changeAgent)),
            row('Replicas', input([...path, 'replicas'], String(item.replicas), `${name} replicas`,
                (value, element) => edit([setText([...path, 'replicas'], value)], element),
                { inputmode: 'numeric', 'data-replicas': name })),
            ...[...fields].map(field =>
                configField(name, item, field, kinds[field] || null, document)),
            whole ? row('Other fields', h('span', { class: 'quiet' },
                'set in code, or the defaults of the class')) : null,
            inCode(...path, 'plugin').length
                ? row('Plugin', h('span', { class: 'quiet' }, 'set in code')) : null);
        }),
        names.length ? adder('Add Deployment', [blank('Name'), pick('Agent', names)],
            (name, agent) => edit([
                setString(['deployments', name, 'agent'], agent),
                setText(['deployments', name, 'replicas'], '1'),
            ])) : h('p', { class: 'quiet' }, 'No agent class is available to add a Deployment.'));
}

function services(document) {
    const workloads = Object.keys(document.deployments || {});
    return section('Services',
        ...Object.entries(document.services || {}).map(([name, item]) => row(name,
            select(['services', name, 'workload'], String(item.workload), `${name} workload`,
                workloads.map(workload => [workload, workload]),
                workload => edit([setString(['services', name, 'workload'], workload)])),
            linkButton('Remove', () => edit(removeServices(document, [name])),
                `Remove Service ${name}`))),
        ...inCode('services').map(item => row(item.path[1], h('span', {}, `calls ${item.text}`),
            h('span', { class: 'quiet' }, 'set in code'))),
        workloads.length ? adder('Add Service', [blank('Name'), pick('Deployment', workloads)],
            (name, workload) => edit([setString(['services', name, 'workload'], workload)])) : null);
}

function route(document, item, index) {
    const path = ['gateway', 'routes', index];
    const services = Object.keys(document.services || {});
    const workload = ((document.services || {})[item.service] || {}).workload;
    const agent = ((document.deployments || {})[workload] || {}).agent;
    const declared = Object.entries((live.agents[agent] || { capabilities: {} }).capabilities)
        .filter(([, effects]) => !effects).map(([name]) => name);
    const chosen = item.capabilities || [];
    const names = [...new Set([...declared, ...chosen])];
    return resource(`route-${index}`, String(item.path), [
        linkButton('Remove', () => edit(removeRoutes(document, other => other === item)),
            `Remove Route ${item.path}`),
    ],
    row('Path', input([...path, 'path'], String(item.path), `Route ${item.path} path`,
        (value, element) => edit([setString([...path, 'path'], value)], element))),
    row('Service', select([...path, 'service'], String(item.service), `Route ${item.path} service`,
        services.map(name => [name, name]),
        name => edit([setString([...path, 'service'], name)]))),
    row('Capabilities', h('span', { class: 'checks' }, ...names.map(name => {
        const box = h('input', {
            type: 'checkbox',
            'data-key': JSON.stringify([...path, 'capabilities', name]),
            onchange: () => edit([{
                op: 'set', path: [...path, 'capabilities'],
                strings: names.filter(other => (other === name ? box.checked : chosen.includes(other))),
            }]),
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
        gateway && names.length ? adder('Add Route', [blank('Path'), pick('Service', names)],
            (path, service) => {
                const target = ['gateway', 'routes', list.length];
                edit([setString([...target, 'path'], path), setString([...target, 'service'], service),
                    { op: 'set', path: [...target, 'capabilities'], strings: [] }]);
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
                edit([value === '' ? remove(path) : setText(path, value)], element),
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
    if (!kept) return;
    for (const element of form.querySelectorAll('[data-key]')) {
        if (element.dataset.key !== kept.key) continue;
        element.focus({ preventScroll: true });
        if (kept.value !== null) element.value = kept.value;
        if (kept.selection != null) element.setSelectionRange(kept.selection, kept.selection);
        break;
    }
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
    show('draft-error', Boolean(draft && draft.error), (draft && draft.error) || '');
}

const isPreviewed = () => previewed !== null && previewed.yaml === yamlText()
    && previewed.instance === live.instance && previewed.generation === live.generation;

function renderActions() {
    if (!live) return;
    const changes = isPreviewed() ? previewed.changes : null;
    const removals = Boolean(changes) && changes.some(item => item.action === 'delete');
    $('form').disabled = busy || Boolean(draft && !draft.view);
    $('yaml').readOnly = busy;
    $('download').disabled = false;
    $('preview').disabled = busy || !live.can_apply || Boolean(draft && !draft.view);
    show('discard-draft', draft !== null);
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
        ? 'Read only. Start pyorchestrate-web with --allow-control to preview and apply.'
        : draft ? 'You have a draft. Nothing changes until you apply it.'
            : 'No draft. The page follows the orchestrator.';
}

function render() {
    if (!live) return;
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
    busy = false;
    epoch += 1;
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
        show('applied', true);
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
choose('form');
loop();
