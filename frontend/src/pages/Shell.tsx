// What is around every page: the header, the search, what is said when the
// orchestrator does not answer, and the question for the token.
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { Outlet, useLocation } from 'react-router';
import { ApiError, isOffline } from '../api/client';
import { changeToken, useConsoleInfo, useEngine } from '../api/queries';
import { type EngineState, engineNow } from '../api/state';
import { time } from '../ui/format';
import { Header, type PageName } from '../ui/Header';
import { ReadingProvider } from '../ui/motion';
import { Notice } from '../ui/Notice';
import { versionsText } from '../ui/versions';
import { lastPart } from './Agents/words';
import { focusHeading, useHeadingAfter } from './focus';
import { useBusy } from './Manifest/useDraft';
import { useKeptRange } from './runsOfEngine';
import { usePlaceOnPage } from './scroll';
import { nameIn } from './search';
import { SearchBox } from './SearchBox';
import styles from './Shell.module.css';
import { Token } from './Token';

const PAGES: Record<string, PageName> = {
    '/map': 'Map', '/agents': 'Agents', '/history': 'History', '/logs': 'Logs',
    '/manifest': 'Manifest',
};

/** Until it is done the orchestrator is asked nothing else, and every page stands still. */
const DOING = { preview: 'Previewing', apply: 'Applying', reading: undefined };

/** The title of the document, and the focus on the heading of another page. */
function usePageName() {
    const { pathname } = useLocation();
    const agent = nameIn(pathname, 'agents');
    const current = agent ? 'Agents' : PAGES[pathname] ?? 'Overview';
    const title = nameIn(pathname, 'workloads')?.name ?? (lastPart(agent?.name ?? '') || current);
    useEffect(() => { document.title = `${title} | PyOrchestrate`; }, [title]);
    const at = useRef(pathname);
    useEffect(() => {
        if (at.current === pathname) return;
        at.current = pathname;
        // Where the page is scrolled to is for usePlaceOnPage to say.
        focusHeading({ preventScroll: true });
    }, [pathname]);
    return current;
}

/** The focus would fall off the page with the form that asked for the token. */
function useFocusAfter(asking: boolean) {
    const asked = useRef(asking);
    useEffect(() => {
        if (asked.current && !asking) focusHeading();
        asked.current = asking;
    }, [asking]);
}

/** Whether to ask for the token, and what to say of the one that was sent. */
function useTokenGate(data: EngineState | undefined, error: Error | null) {
    const client = useQueryClient();
    const [sent, setSent] = useState(false);
    if (sent && data && !error) setSent(false);
    const locked = error instanceof ApiError && error.kind === 'locked' ? error : null;
    // It stays while the token is checked, or its field would be lost.
    const waiting = sent && !data && !error;
    // Status 0: the token could not even be sent, and the message says why.
    const refusal = locked && sent
        ? (locked.status ? 'This token is not accepted' : locked.message) : undefined;
    const send = (token: string) => {
        setSent(true);
        changeToken(client, token);
    };
    return { asking: Boolean(locked) || waiting, waiting, refusal, send };
}

function Connecting({ error }: { error: Error | null }) {
    // A page may be opened before the first reading: its heading takes over the focus.
    const page = useRef<HTMLElement>(null);
    useHeadingAfter(page);
    return (
        <main ref={page}>
            <h1 tabIndex={-1}>Connecting to the orchestrator</h1>
            {error && <p className={styles.why}>{error.message}</p>}
        </main>
    );
}

function Lost({ data, error }: { data: EngineState; error: Error }) {
    return (
        <div className={styles.lost}>
            <Notice title={isOffline(error) ? 'The orchestrator is not answering' : error.message}>
                What you see is from {time(data.clock.engine, engineNow(data))}.
            </Notice>
        </div>
    );
}

export function Shell() {
    const { data, error } = useEngine();
    const info = useConsoleInfo().data;
    const current = usePageName();
    usePlaceOnPage();
    const home = useKeptRange()('/');
    const gate = useTokenGate(data, error);
    useFocusAfter(gate.asking);
    const shown = gate.asking ? undefined : data;
    const stale = Boolean(shown && error);
    const busy = useBusy();
    // A refusal is an answer: the orchestrator is there.
    const lost = stale && isOffline(error);
    const page = shown ? (
        <>
            {error && <Lost data={shown} error={error} />}
            {/* Faded: nobody knows the state of now. */}
            <div className={stale ? styles.stale : undefined} data-stale={stale || undefined}>
                <Outlet />
            </div>
        </>
    ) : <Connecting error={error} />;
    return (
        <ReadingProvider value={data?.clock.local}>
            <Header current={current} home={home} lost={lost} doing={busy ? DOING[busy] : undefined}
                address={shown && info?.socket.replace(/^tcp:\/\//, '')}
                versions={info && versionsText(info.version, info.orchestrator_version)}
                search={shown && <SearchBox workloads={shown.workloads} agents={shown.agents} />} />
            {gate.asking
                ? <Token waiting={gate.waiting} refusal={gate.refusal} onSend={gate.send} />
                : page}
        </ReadingProvider>
    );
}
