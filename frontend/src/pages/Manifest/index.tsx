// The page that changes the running configuration. Nothing changes before a preview
// of it has been seen, and the draft is lost only by discarding it.
import { useRef, useState } from 'react';
import { useEngine } from '../../api/queries';
import type { EngineState } from '../../api/state';
import type { ManifestState } from '../../api/types';
import { Choice } from '../../ui/Choice';
import { Digits } from '../../ui/Digits';
import { Headline } from '../../ui/Headline';
import { Notice } from '../../ui/Notice';
import { Changes } from './Changes';
import { ConfigMaps } from './ConfigMaps';
import { Deployments } from './Deployments';
import { refusals, viewOf } from './draft';
import styles from './Manifest.module.css';
import { Capacity, Jobs } from './Others';
import { Routes } from './Routes';
import { Services } from './Services';
import { useDraft, useStillUnderPointer } from './useDraft';
import { useStillField } from './useStillField';
import { noteOf } from './words';
import { Yaml } from './Yaml';

const VIEWS = [{ value: 'form', label: 'Form' }, { value: 'yaml', label: 'YAML' }];

function Elsewhere({ lines }: { lines: string[] }) {
    return (
        <Notice title="The orchestrator changed while you were editing">
            Your draft is untouched: preview it again to see what it would do now.
            <ul className={styles.elsewhere} aria-label="Changed elsewhere">
                {lines.map((line, i) => <li key={`${i} ${line}`}>{line}</li>)}
            </ul>
        </Notice>
    );
}

function Form({ live, data, shown }: { live: ManifestState; data: EngineState; shown: boolean }) {
    const { state } = useDraft();
    const view = viewOf(state);
    const { workloads } = data;
    const wrong = state.draft !== null && !state.draft.view;
    const box = useRef<HTMLFieldSetElement>(null);
    useStillField(box);
    return (
        // The form is of a text that can be read, and not while it is being applied.
        <fieldset ref={box} className={`${styles.form} ${wrong ? styles.off : ''}`}
            aria-label="Configuration" hidden={!shown} disabled={wrong || state.busy !== null}>
            <Deployments live={live} view={view} workloads={workloads} />
            <ConfigMaps live={live} view={view} />
            <Services live={live} view={view} />
            <Routes live={live} view={view} />
            <Capacity live={live} view={view} />
            <Jobs workloads={workloads} />
        </fieldset>
    );
}

function Loaded({ live, data, refusal, answered }: {
    live: ManifestState; data: EngineState; refusal?: string; answered: boolean;
}) {
    const { store, state } = useDraft();
    const [shown, setShown] = useState('form');
    useStillUnderPointer(store);
    const { note, tone } = noteOf(state, answered && !refusal);
    // Just opened, the state may be of the last visit: it is not one to apply on.
    const current = answered && data.manifest !== null && !refusal;
    const drafted = state.draft !== null || refusals(state) > 0;
    return (
        <main className={`${styles.page} ${drafted ? styles.drafted : ''}`}>
            <div className={styles.top}>
                <Headline title="Manifest" note={note} tone={tone}>
                    Generation <Digits value={live.generation} />
                </Headline>
                {refusal && (
                    <div className={styles.notice}>
                        <Notice>{refusal}. This is the last known state.</Notice>
                    </div>
                )}
                {state.elsewhere.length > 0 && (
                    <div className={styles.notice}><Elsewhere lines={state.elsewhere} /></div>
                )}
                <div className={styles.views}>
                    <Choice label="View" options={VIEWS} value={shown} onChange={setShown} />
                </div>
            </div>
            <div className={styles.body}>
                {/* Both stay: what is written to add something is in one of them. */}
                <Form live={live} data={data} shown={shown === 'form'} />
                {shown === 'yaml' && <Yaml />}
            </div>
            <Changes live={live} workloads={data.workloads} current={current} />
        </main>
    );
}

export function Manifest() {
    const { data, error } = useEngine({ manifest: true });
    const { live } = useDraft().state;
    // The Shell shows the page only with data.
    if (!data) return null;
    const { manifest } = data;
    const refusal = manifest && 'refusal' in manifest ? manifest.refusal : undefined;
    if (live) return <Loaded live={live} data={data} refusal={refusal} answered={!error} />;
    return (
        <main>
            <Headline title="Manifest">
                {refusal ? 'Not available here' : 'Reading the configuration'}
            </Headline>
            {refusal && <div className={styles.notice}><Notice>{refusal}</Notice></div>}
        </main>
    );
}
