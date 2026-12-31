// The page that changes the running configuration. Nothing changes before a preview
// of it has been seen, and the draft is lost only by discarding it.
import {
    Activity, memo, type RefObject, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from 'react';
import { useEngine } from '../../api/queries';
import type { EngineState } from '../../api/state';
import type { ManifestState } from '../../api/types';
import { Choice } from '../../ui/Choice';
import { Digits } from '../../ui/Digits';
import { Headline } from '../../ui/Headline';
import { Notice } from '../../ui/Notice';
import { useHeadingAfter } from '../focus';
import { Changes } from './Changes';
import { ConfigMaps } from './ConfigMaps';
import { GoTo, Index } from './Contents';
import { Deployments } from './Deployments';
import { baseOf, isWrong, refusals, viewOf } from './draft';
import { partsOf } from './entries';
import { FoldsOf, useFolds } from './folds';
import styles from './Manifest.module.css';
import { Jobs } from './Jobs';
import { Capacity } from './Others';
import { Routes } from './Routes';
import { Services } from './Services';
import { useDraft, useStillUnderPointer } from './useDraft';
import { useStillField } from './useStillField';
import { Whereabouts } from './whereabouts';
import { codeJobs, noteOf } from './words';
import { Yaml } from './Yaml';

const VIEWS = [{ value: 'form', label: 'Form' }, { value: 'yaml', label: 'YAML' }];

function Elsewhere({ lines }: { lines: string[] }) {
    return (
        <Notice title="The orchestrator changed while you were editing" urgent>
            Your draft is untouched: preview it again to see what it would do now.
            <ul className={styles.elsewhere} aria-label="Changed elsewhere">
                {lines.map((line, i) => <li key={`${i} ${line}`}>{line}</li>)}
            </ul>
        </Notice>
    );
}

const Form = memo(function Form({ data, whereabouts }: {
    data: EngineState; whereabouts: Whereabouts;
}) {
    const { state } = useDraft();
    const live = baseOf(state);
    const view = viewOf(state);
    const { workloads } = data;
    return (
        <div className={`${styles.form} ${isWrong(state) ? styles.off : ''}`} role="group"
            aria-label="Configuration">
            <Deployments live={live} view={view} workloads={workloads} />
            <ConfigMaps live={live} view={view} />
            <Services live={live} view={view} />
            <Routes live={live} view={view} />
            <Capacity live={live} view={view} />
            <Jobs live={live} view={view} workloads={workloads} whereabouts={whereabouts} />
        </div>
    );
});

/** What is read in the form that `body` holds, while it is shown. */
function useWhereabouts(
    body: RefObject<HTMLElement | null>, isShown: boolean, reveal: Whereabouts['reveal'],
): Whereabouts {
    const [whereabouts] = useState(() => new Whereabouts());
    useLayoutEffect(() => { whereabouts.reveal = reveal; });
    useEffect(() => (isShown ? whereabouts.attach(body.current!) : undefined),
        [whereabouts, body, isShown]);
    // After useStillField, which may scroll the page.
    useLayoutEffect(() => { if (isShown) whereabouts.drawn(); });
    return whereabouts;
}

function Loaded({ live, data, refusal, answered }: {
    live: ManifestState; data: EngineState; refusal?: string; answered: boolean;
}) {
    const { store, state } = useDraft();
    const [shown, setShown] = useState('form');
    useStillUnderPointer(store);
    const page = useRef<HTMLElement>(null);
    const body = useRef<HTMLDivElement>(null);
    useStillField(body);
    const isForm = shown === 'form';
    const jobsInCode = codeJobs(state, data.workloads).length;
    const parts = useMemo(() => partsOf(state, jobsInCode), [state, jobsInCode]);
    const { folds, reveal } = useFolds(state, parts, page);
    const index = { whereabouts: useWhereabouts(body, isForm, reveal), parts };
    const { note, tone } = noteOf(state, answered && !refusal);
    // Just opened, the state may be of the last visit: it is not one to apply on.
    const current = answered && data.manifest !== null && !refusal;
    // One column: on top, where a draft can be previewed and a reason is read.
    const drafted = state.draft !== null || refusals(state) > 0 || state.failure !== null;
    return (
        <main ref={page} className={`${styles.page} ${drafted ? styles.drafted : ''}`}>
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
                {/* Out of what holds the field in use still: it stays by itself. */}
                {isForm && <GoTo {...index} />}
                <div ref={body}>
                    {/* It stays, with what is open in it, and is not drawn at each key of the text. */}
                    <Activity mode={isForm ? 'visible' : 'hidden'}>
                        <FoldsOf value={folds}>
                            <Form data={data} whereabouts={index.whereabouts} />
                        </FoldsOf>
                    </Activity>
                    {!isForm && <Yaml />}
                </div>
            </div>
            <Changes workloads={data.workloads} current={current}
                index={isForm && <Index {...index} />}
                onGo={isForm ? index.whereabouts.go : undefined} />
        </main>
    );
}

/** Before the configuration is read, or when it cannot be. */
function Waiting({ refusal }: { refusal?: string }) {
    const page = useRef<HTMLElement>(null);
    useHeadingAfter(page);
    return (
        <main ref={page}>
            <Headline title="Manifest">
                {refusal ? 'Not available here' : 'Reading the configuration'}
            </Headline>
            {refusal && <div className={styles.notice}><Notice>{refusal}</Notice></div>}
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
    return <Waiting refusal={refusal} />;
}
