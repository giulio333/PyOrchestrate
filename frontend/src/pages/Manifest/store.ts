// The draft lives here, outside the page: going to another page, or being asked for
// the token again, does not lose it. Edits are carried out one at a time, in order.
import type { QueryClient } from '@tanstack/react-query';
import { ApiError, request } from '../../api/client';
import { askForManifest, ENGINE_KEY, holdReadings, isRefusedToken, lock } from '../../api/queries';
import type { EngineState, ManifestReading } from '../../api/state';
import type { JobDefinition, ManifestState, ManifestView, NamedJob } from '../../api/types';
import { isWrong, reasonOf, whyStopped } from './answers';
import {
    canApply, canPreview, type DraftState, formOf, isEditing, isOnlyDrafted,
    isWrong as isUnread, type Preview, START, viewOf, yamlOf,
} from './draft';
import { type Build, jobEdits, lookUp, Refused } from './edits';
import { exists } from './fields';
import { type DraftAction, reduce } from './reduce';

// After the last key, for the text as a whole.
const CHECK_MS = 400;
// More than the server waits for the orchestrator: 5 s to find it, 30 s for its answer.
const PATIENCE_MS = 40_000;
const LEAVE = 'Enter the field and leave it to send it again';
// A press that ends takes less; of one on a scrollbar the end may never be told.
const HOLD_MS = 3000;
// What a person does with a control: the click has ended, and the browser would put
// back a control whose new state is not drawn at once.
const DIRECT = new Set<DraftAction['type']>(['typed', 'adding', 'confirmed', 'overridden']);

/** The field an edit comes from, and what was typed in it. */
export interface Typed {
    key: string;
    value: string;
    again?: string;  // What sends it again, when leaving the field does not.
}

export class DraftStore {
    state: DraftState = START;
    /** What the page shows while the pointer is down. */
    private held: DraftState | null = null;
    private holding: ReturnType<typeof setTimeout> | undefined;
    private readonly listeners = new Set<() => void>();
    private queue: Promise<unknown> = Promise.resolve();
    private timer: ReturnType<typeof setTimeout> | undefined;
    private lastRead: ManifestReading | null = null;
    private stopAsking: (() => void) | null = null;
    /** The Jobs that the YAML names are being read. */
    private isReading = false;
    private readonly client: QueryClient;

    constructor(client: QueryClient) {
        this.client = client;
        client.getQueryCache().subscribe(() => this.look());
        this.look();
    }

    readonly subscribe = (listener: () => void) => {
        this.listeners.add(listener);
        return () => { this.listeners.delete(listener); };
    };

    readonly shown = () => this.held ?? this.state;

    readonly dispatch = (action: DraftAction) => {
        const before = this.shown();
        if (DIRECT.has(action.type)) this.held = null;
        this.state = reduce(this.state, action);
        if (this.state.busy === null) {
            this.stopAsking?.();
            this.stopAsking = null;
        }
        if (this.shown() !== before) this.tell();
        void this.readNamed();
    };

    /** What is drawn is what there is, and nothing on its way will change it. */
    get isDrawn() { return this.shown() === this.state && !this.state.pending; }

    private tell() {
        for (const listener of this.listeners) listener();
    }

    /** Nothing moves under the pointer: a click needs its button where it began. */
    readonly hold = () => {
        this.held ??= this.state;
        clearTimeout(this.holding);
        this.holding = setTimeout(this.release, HOLD_MS);
    };

    readonly release = () => {
        clearTimeout(this.holding);
        const { held } = this;
        this.held = null;
        if (held && held !== this.state) this.tell();
    };

    private look() {
        const { data } = this.client.getQueryState<EngineState>(ENGINE_KEY) ?? {};
        const reading = data?.manifest;
        if (!reading || reading === this.lastRead) return;
        const { workloads } = data;
        this.lastRead = reading;
        const { asked } = reading;
        if (!('state' in reading)) {
            if (asked >= this.state.epoch) this.dispatch({ type: 'unread' });
            return;
        }
        this.dispatch({ type: 'received', live: reading.state, asked, workloads });
        const { draft } = this.state;
        if (draft?.unchecked) void this.check(draft.yaml);
    }

    /** Without a `body` it is only read. */
    private async ask<T>(path: string, body?: unknown, patience?: number): Promise<T> {
        // Known already: it is asked for, and must not be sent again meanwhile.
        if (isRefusedToken(this.client)) throw new Error('The token was not accepted');
        try {
            return await request<T>(`/api/manifest${path}`, body, undefined, patience);
        } catch (error) {
            if (error instanceof ApiError && error.kind === 'locked') lock(this.client, error);
            throw error;
        }
    }

    /** The number of the next edit: once so many are answered, its value is drawn. */
    get ticket() { return this.state.answered + this.state.pending + 1; }

    /**
     * `build` gets the view the previous edit left, because the one the user saw may
     * have moved on: positions and lists would be wrong. Resolves to whether the edit
     * was accepted.
     */
    readonly edit = (build: Build, field?: Typed): Promise<boolean> => {
        this.dispatch({ type: 'sent', key: field?.key });
        const result = this.queue.then(() => this.carryOut(build, field));
        this.queue = result;
        return result;
    };

    private async carryOut(build: Build, field?: Typed): Promise<boolean> {
        const { busy, routes: { known } } = this.state;
        let edits;
        try {
            // The state read back will take the place of the draft, and of this in it.
            if (busy === 'apply' || busy === 'reading') throw new Error('an apply is under way');
            if (field && !exists(formOf(this.state), field.key)) {
                throw new Error('the field is no longer there');
            }
            edits = build(viewOf(this.state), known);
        } catch (error) {
            const { message } = error as Error;
            this.dispatch(error instanceof Refused ? { type: 'failed', detail: message, ...field }
                : { type: 'failed', detail: `This edit cannot be made here: ${message}` });
            return false;
        }
        if (!edits.length) {
            this.dispatch({ type: 'unneeded', key: field?.key });
            return true;
        }
        try {
            const { yaml, view } = await this.ask<{ yaml: string; view: ManifestView }>(
                '/draft', { yaml: yamlOf(this.state), edits });
            const made = { edits, on: known };
            this.dispatch({ type: 'edited', yaml, view, key: field?.key, made });
            return true;
        } catch (error) {
            // Not a key: in a value of several lines Enter is a line, and some have none.
            const again = field && !isWrong(error) ? `. ${field.again ?? LEAVE}` : '';
            this.dispatch({ type: 'failed', detail: reasonOf(error) + again, ...field });
            return false;
        }
    }

    /**
     * Reads one Job of the program. It is not among the edits: reading may take long.
     * Resolves to its definition, unless there is none or nobody wants it any more.
     */
    private async read(name: string): Promise<NamedJob | null> {
        this.dispatch({ type: 'opening', name });
        try {
            const { job, agents, instance } = await this.ask<ManifestState & { job: JobDefinition }>(
                `?job=${encodeURIComponent(name)}`);
            if (!lookUp(this.state.opening, name)) return null;  // Discarded meanwhile.
            if (instance !== this.state.live?.instance) {
                throw new Error('The orchestrator was started again. Press Manage here again.');
            }
            const found = { ...job, agents };
            this.dispatch({ type: 'opened', job: found, instance });
            return found;
        } catch (error) {
            if (lookUp(this.state.opening, name)) {
                this.dispatch({ type: 'unopened', name, detail: reasonOf(error) });
            }
            return null;
        }
    }

    private isOpening(name: string) {
        const opening = lookUp(this.state.opening, name);
        return opening !== undefined && opening.failed === undefined;
    }

    /** Takes over a Job of the program, as it is. Resolves to whether the draft has it. */
    readonly openJob = async (name: string): Promise<boolean> => {
        if (this.isOpening(name)) return false;
        const job = await this.read(name);
        if (!job) return false;
        await this.queue;
        if (!lookUp(this.state.opening, name)) return false;
        const detail = this.whyNotNow();
        const done = detail === undefined && await this.edit(jobEdits(job));
        this.dispatch({ type: 'unopened', name, detail });
        return done;
    };

    /** What the person did while the Job was read, when it cannot be put in the draft. */
    private whyNotNow(): string | undefined {
        const { busy } = this.state;
        if (busy === 'apply' || busy === 'reading') return 'An apply was under way. Press Manage here again.';
        // Its text would be written over, and nobody knows what it says.
        return isUnread(this.state) ? 'The YAML was being written. Press Manage here again.' : undefined;
    }

    /** A Job of the program that the YAML names, and nobody has asked for. */
    private nextNamed(): string | undefined {
        const { state } = this;
        if (!state.draft || isUnread(state) || state.busy) return undefined;
        const { data } = this.client.getQueryState<EngineState>(ENGINE_KEY) ?? {};
        // One that the draft adds is not among the workloads, and nowhere to be read.
        return data?.workloads.find(({ name, workload_type }) => workload_type === 'job'
            && !lookUp(state.opened, name) && !lookUp(state.opening, name)
            && isOnlyDrafted(state, name))?.name;
    }

    /** Reads those that the YAML names, once each and one at a time: they may be hundreds. */
    private async readNamed() {
        if (this.isReading) return;
        this.isReading = true;
        for (let name = this.nextNamed(); name !== undefined; name = this.nextNamed()) {
            await this.readForDraft(name);
        }
        this.isReading = false;
    }

    private async readForDraft(name: string) {
        if (await this.read(name)) this.dispatch({ type: 'unopened', name });
    }

    /** Those that the preview found otherwise than they were read. */
    private async readChanged(versions: Preview['jobs']) {
        for (const [name, version] of Object.entries(versions)) {
            const isOld = lookUp(this.state.opened, name)?.version !== version;
            if (version !== null && isOld && isOnlyDrafted(this.state, name)
                && !this.isOpening(name)) await this.readForDraft(name);
        }
    }

    /** The YAML, as it is typed. An edit on its way would be made on another text. */
    readonly type = (yaml: string) => {
        if (this.state.busy || this.state.pending) return;
        clearTimeout(this.timer);
        this.dispatch({ type: 'typed', yaml });
        this.timer = setTimeout(() => void this.check(yaml), CHECK_MS);
    };

    private async check(yaml: string) {
        if (this.state.draft?.yaml !== yaml) return;
        this.dispatch({ type: 'checking' });
        const checked = { type: 'checked', yaml, view: null, error: null, unchecked: false } as const;
        try {
            const { view } = await this.ask<{ view: ManifestView }>('/draft', { yaml });
            this.dispatch({ ...checked, view });
        } catch (error) {
            this.dispatch({ ...checked, error: reasonOf(error), unchecked: !isWrong(error) });
        }
    }

    readonly discard = async () => {
        await this.queue;  // Leaving a field to press the button may have sent one.
        if (this.state.busy) return;
        clearTimeout(this.timer);
        this.dispatch({ type: 'discarded' });
    };

    readonly loadPrevious = async () => {
        await this.queue;
        const { previous, busy } = this.state;
        if (previous === null || busy || isEditing(this.state)) return;
        this.dispatch({ type: 'typed', yaml: previous });
        await this.check(previous);
    };

    /** Send something the orchestrator takes its time for, and read again after it. */
    private async submit<T>(what: 'preview' | 'apply', body: object): Promise<T | null> {
        this.dispatch({ type: 'submitted', what });
        const release = holdReadings(this.client);
        try {
            const answer = await this.ask<T>(`/${what}`, body, PATIENCE_MS);
            // The state read back must have been asked after this moment.
            if (what === 'apply') this.dispatch({ type: 'applied', at: performance.now() });
            return answer;
        } catch (error) {
            const detail = whyStopped(error, what);
            this.dispatch({ type: 'stopped', what, detail, at: performance.now() });
            return null;
        } finally {
            release();
        }
    }

    readonly preview = async () => {
        await this.queue;
        if (!canPreview(this.state)) return;
        const { instance, generation } = this.state.live!;
        const yaml = yamlOf(this.state);
        const answer = await this.submit<Pick<Preview, 'changes' | 'jobs'>>(
            'preview', { yaml, expected_generation: generation, expected_instance: instance });
        if (!answer) return;
        const { changes, jobs } = answer;
        this.dispatch({ type: 'previewed', yaml, instance, generation, changes, jobs });
        void this.readChanged(jobs);
    };

    readonly apply = async () => {
        await this.queue;
        if (!canApply(this.state)) return;
        const { previewed, confirmed } = this.state;
        // Also when the page is left: what was applied has to be read back.
        const stop = askForManifest(this.client);
        const applied = this.submit('apply', {
            yaml: previewed!.yaml, expected_generation: previewed!.generation,
            expected_instance: previewed!.instance, expected_jobs: previewed!.jobs,
            prune: confirmed,
        });
        this.stopAsking = stop;
        await applied;
    };
}

const stores = new WeakMap<QueryClient, DraftStore>();

export function storeOf(client: QueryClient): DraftStore {
    let store = stores.get(client);
    if (!store) stores.set(client, store = new DraftStore(client));
    return store;
}
