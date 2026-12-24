// What would happen, and the one button that first asks and then does it.
import { type KeyboardEvent, useEffect, useState } from 'react';
import type { ManifestState, Workload } from '../../api/types';
import { Button } from '../../ui/Button';
import { ChangeRow } from '../../ui/ChangeRow';
import { Check } from '../../ui/Check';
import { Notice } from '../../ui/Notice';
import pages from '../Overview.module.css';
import {
    canApply, canDiscard, canPreview, type DraftState, isEditing, isPreviewed, removals, yamlOf,
} from './draft';
import styles from './Manifest.module.css';
import { changeRows, type Row } from './rows';
import { useDraft } from './useDraft';
import { fileOf } from './words';

// As long as two presses can be one double click.
const ARM_MS = 500;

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

function Change({ name, removed, word, fields, effect }: Row) {
    const [only] = fields;
    return (
        <li>
            {fields.length === 1
                ? <ChangeRow name={name} {...only!} effect={effect} />
                : <ChangeRow name={name} after={word} removed={removed} fields={fields}
                    effect={effect} />}
        </li>
    );
}

function Previewed() {
    const { store, state } = useDraft();
    if (!isPreviewed(state)) return null;
    const rows = changeRows(state);
    const going = removals(state);
    return (
        <>
            <ul className={styles.changes} aria-label="Changes">
                {rows.map(row => <Change key={`${row.name} ${row.word ?? ''}`} {...row} />)}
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

function Keep({ live, workloads }: { live: ManifestState; workloads: Workload[] }) {
    const { store, state } = useDraft();
    // Loading it over a draft would lose the draft.
    const canGoBack = state.previous !== null && !isEditing(state) && state.busy === null
        && state.previous !== yamlOf(state);
    return (
        <section aria-label="Keep it after a restart">
            <h2 className={pages.heading}>Keep it after a restart</h2>
            <p className={styles.why}>
                Applying changes what is running, not your file. Download the YAML to start from
                here next time.
            </p>
            <div className={styles.buttons}>
                <Button wide onClick={() => save(fileOf(yamlOf(store.state), live, workloads))}>
                    Download YAML
                </Button>
                {canGoBack && (
                    <Button kind="plain" wide onClick={() => void store.loadPrevious()}>
                        Load previous version
                    </Button>
                )}
            </div>
        </section>
    );
}

export function Changes({ live, workloads, current }: {
    live: ManifestState; workloads: Workload[]; current: boolean;
}) {
    const { store, state } = useDraft();
    return (
        <aside className={`${pages.aside} ${styles.aside}`}>
            <section aria-label="Changes">
                <h2 className={pages.heading}>Changes</h2>
                <Previewed />
                <div className={styles.buttons}>
                    <Main current={current} />
                    {state.stopped && <Notice tone="bad">{state.stopped}</Notice>}
                    {canDiscard(state) && (
                        <Button kind="plain" wide onClick={() => void store.discard()}>
                            Discard draft
                        </Button>
                    )}
                </div>
            </section>
            <Keep live={live} workloads={workloads} />
        </aside>
    );
}
