// What would happen, and the one button that first asks and then does it.
import {
    type KeyboardEvent, type ReactNode, type RefObject, useEffect, useLayoutEffect, useRef, useState,
} from 'react';
import type { Workload } from '../../api/types';
import { Button } from '../../ui/Button';
import { ChangeRow } from '../../ui/ChangeRow';
import { Check } from '../../ui/Check';
import { Notice } from '../../ui/Notice';
import pages from '../Overview.module.css';
import {
    canApply, canDiscard, canPreview, type DraftState, isEditing, isPreviewed, removals, yamlOf,
} from './draft';
import styles from './Manifest.module.css';
import { Removable } from './Parts';
import { changeRows, type Row } from './rows';
import { useDraft } from './useDraft';
import { fileOf } from './words';

// As long as two presses can be one double click.
const ARM_MS = 500;

type Go = (place: string) => void;

const things = (count: number, name: string) => `${count} ${name}${count === 1 ? '' : 's'}`;

/** False for a moment after `preview` is drawn: nobody has read it yet. */
function useArmed(preview: object | null): boolean {
    const [armed, setArmed] = useState<object | null>(null);
    useEffect(() => {
        const timer = setTimeout(() => setArmed(preview), ARM_MS);
        return () => clearTimeout(timer);
    }, [preview]);
    return armed === preview;
}

function mainLabel({ busy, previewed }: DraftState, applies: boolean): string {
    if (busy === 'apply') return 'Applying';
    if (busy === 'reading') return 'Applied';
    return applies ? `Apply ${things(previewed!.changes.length, 'change')}` : 'Preview changes';
}

/** Preview, then apply. `current`: the last reading brought the state. */
function Main({ current }: { current: boolean }) {
    const { store, state } = useDraft();
    const applies = isPreviewed(state) && state.previewed!.changes.length > 0;
    const armed = useArmed(state.previewed);
    // What is applied is the preview that is drawn: the store checks that it still holds.
    const ready = applies ? canApply(state) && armed : canPreview(state);
    // Held down, Enter would ask and then do it.
    const once = (event: KeyboardEvent) => { if (event.repeat) event.preventDefault(); };
    return (
        <div onKeyDown={once}>
            <Button kind="main" wide blocked={!ready || !current}
                onClick={() => void (applies ? store.apply() : store.preview())}>
                {mainLabel(state, applies)}
            </Button>
        </div>
    );
}

function Change({ name, at, removed, word, fields, effect, onGo }: Row & { onGo?: Go }) {
    const [only] = fields;
    const onName = at !== undefined && onGo ? () => onGo(at) : undefined;
    return (
        <li>
            {fields.length === 1
                ? <ChangeRow name={name} onName={onName} {...only!} effect={effect} />
                : <ChangeRow name={name} onName={onName} after={word} removed={removed}
                    fields={fields} effect={effect} />}
        </li>
    );
}

/** A new preview is seen from its beginning: it says what the button under it will do. */
function useSeen(title: RefObject<HTMLElement | null>, preview: object | null) {
    const last = useRef(preview);
    useLayoutEffect(() => {
        if (last.current === preview) return;
        last.current = preview;
        if (!preview) return;
        const { top } = title.current!.getBoundingClientRect();
        // With the title at the bottom of the screen, the list would be under it.
        if (top < 0 || top > window.innerHeight / 2) {
            title.current!.scrollIntoView({ block: 'start', behavior: 'instant' });
        }
    }, [title, preview]);
}

function Previewed({ onGo }: { onGo?: Go }) {
    const { store, state } = useDraft();
    if (!isPreviewed(state)) return null;
    const rows = changeRows(state);
    const going = removals(state);
    return (
        <>
            <ul className={styles.changes} aria-label="Changes">
                {rows.map(row => (
                    <Change key={`${row.name} ${row.word ?? ''}`} {...row} onGo={onGo} />
                ))}
                {!rows.length && <li>No changes</li>}
            </ul>
            {going > 0 && (
                <Check checked={state.confirmed} disabled={state.busy !== null}
                    onChange={on => store.dispatch({ type: 'confirmed', on })}>
                    Remove {things(going, 'resource')}
                </Check>
            )}
        </>
    );
}

function save(text: string) {
    const url = URL.createObjectURL(new Blob([text], { type: 'application/yaml' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'orchestrator.yaml';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Keep({ workloads }: { workloads: Workload[] }) {
    const { store } = useDraft();
    return (
        <section aria-label="Keep it after a restart">
            <h2 className={pages.heading}>Keep it after a restart</h2>
            <p className={styles.why}>
                Applying changes what is running, not your file. Download the YAML to start from
                here next time.
            </p>
            <Button wide onClick={() => save(fileOf(store.state, workloads))}>
                Download YAML
            </Button>
        </section>
    );
}

/**
 * `index`: of the form, unless there are changes to read in its place. `onGo` leads to
 * a place of the form, while it is shown.
 */
export function Changes({ workloads, current, index, onGo }: {
    workloads: Workload[]; current: boolean; index: ReactNode; onGo?: Go;
}) {
    const { store, state } = useDraft();
    // Loading it over a draft would lose the draft.
    const canGoBack = state.previous !== null && state.previous !== yamlOf(state)
        && state.busy === null && !isEditing(state);
    const title = useRef<HTMLHeadingElement>(null);
    useSeen(title, state.previewed);
    return (
        <aside className={`${pages.aside} ${styles.aside}`}>
            <section aria-label="Changes">
                <h2 ref={title} className={`${pages.heading} ${styles.title}`} tabIndex={-1}>
                    Changes
                </h2>
                {/* Here before what it announces. */}
                <div aria-live="polite"><Previewed onGo={onGo} /></div>
                <div className={styles.buttons}>
                    <Main current={current} />
                    {state.stopped && <Notice tone="bad">{state.stopped}</Notice>}
                    {state.failure && <Notice tone="bad">{state.failure}</Notice>}
                    {/* Pressed, each of them goes. */}
                    {canDiscard(state) && (
                        <Removable>
                            <Button kind="plain" wide onClick={() => void store.discard()}>
                                Discard draft
                            </Button>
                        </Removable>
                    )}
                    {canGoBack && (
                        <Removable>
                            <Button kind="plain" wide onClick={() => void store.loadPrevious()}>
                                Load previous version
                            </Button>
                        </Removable>
                    )}
                </div>
            </section>
            {!(isPreviewed(state) && state.previewed!.changes.length) && index}
            <Keep workloads={workloads} />
        </aside>
    );
}
