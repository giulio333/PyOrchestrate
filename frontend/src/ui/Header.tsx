import { type ReactNode, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Link, useLocation } from 'react-router';
import styles from './Header.module.css';
import hidden from './hidden.module.css';
import { Mark } from './Mark';
import { useReducedMotion } from './motion';
import { ThemeChoice } from './ThemeChoice';
import type { VersionsText } from './versions';

export type PageName = 'Overview' | 'Map' | 'Agents' | 'History' | 'Logs' | 'Manifest';

export interface HeaderProps {
    current: PageName;
    /** Where the Overview is, with what of the address it keeps. */
    home?: string;
    /** Of the orchestrator; without it nothing is said about the connection. */
    address?: string;
    /** Shown after the address. */
    versions?: VersionsText;
    /** Set when the orchestrator stops answering. */
    lost?: boolean;
    /** What the orchestrator is at, in place of its address: nothing else is asked of it. */
    doing?: string;
    search?: ReactNode;
}

/** The orchestrator and how it answers: its address and version, or what it is at. */
function Connection({ address, versions, lost, doing }: HeaderProps) {
    const at = lost ? 'Not answering' : doing ?? address;
    return (
        <div className={`${styles.link} ${lost ? styles.lost : ''}`}>
            <span className={styles.address}>{at}</span>
            {versions && at === address && (
                <span className={versions.differ ? styles.differ : styles.version}
                    title={versions.spoken}>
                    <span aria-hidden={versions.spoken ? true : undefined}>· {versions.shown}</span>
                    {versions.spoken && <span className={hidden.hidden}>{versions.spoken}</span>}
                </span>
            )}
        </div>
    );
}

/** On a phone the search is a sign, and once pressed a field in place of the first line. */
function usePhoneSearch() {
    // Where it was opened: whatever was chosen in it leaves that place, and closes it.
    const { key } = useLocation();
    const [openAt, setOpenAt] = useState<string | null>(null);
    const field = useRef<HTMLDivElement>(null);
    const sign = useRef<HTMLButtonElement>(null);
    // Drawn at once: a phone shows its keyboard only for a focus given during the press.
    const open = () => {
        flushSync(() => setOpenAt(key));
        field.current?.querySelector('input')?.focus();
    };
    const close = () => {
        flushSync(() => setOpenAt(null));
        // Not shown, and so not focused, where there is room for the field.
        sign.current?.focus();
    };
    return { opened: openAt === key, field, sign, open, close, leave: () => setOpenAt(null) };
}

export function Header(props: HeaderProps) {
    const { current, home = '/', address, doing, search } = props;
    const mark = (name: PageName) => (current === name ? 'page' : undefined);
    const moves = !useReducedMotion();
    const { opened, field, sign, open, close, leave } = usePhoneSearch();
    return (
        <header className={`${styles.header} ${search && opened ? styles.searching : ''}`}>
            <Link className={styles.mark} to={home} viewTransition={moves} aria-label="PyOrchestrate, overview">
                <Mark />
            </Link>
            {search && (
                <div ref={field} className={styles.search} onBlur={({ currentTarget, relatedTarget }) => {
                    // To nothing is the keyboard of the phone put away: the names found stay.
                    if (relatedTarget && !currentTarget.contains(relatedTarget)) leave();
                }} onKeyDown={event => {
                    if (opened && event.key === 'Escape') close();
                }}>
                    {search}
                    <button type="button" className={styles.sign} aria-label="Close search" onClick={close}>
                        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                            <path d="M4 4l12 12M16 4L4 16" />
                        </svg>
                    </button>
                </div>
            )}
            <nav className={styles.pages} aria-label="Pages">
                <Link to={home} viewTransition={moves} aria-current={mark('Overview')}>Overview</Link>
                <Link to="/map" aria-current={mark('Map')}>Map</Link>
                <Link to="/agents" aria-current={mark('Agents')}>Agents</Link>
                <Link to="/history" aria-current={mark('History')}>History</Link>
                <Link to="/logs" aria-current={mark('Logs')}>Logs</Link>
                <Link to="/manifest" aria-current={mark('Manifest')}>Manifest</Link>
            </nav>
            <div className={styles.side}>
                {(address || doing) && <Connection {...props} />}
                <div className={styles.tools}>
                    {search && (
                        <button ref={sign} type="button" className={styles.sign} aria-label="Open search"
                            onClick={open}>
                            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                                <circle cx="8.5" cy="8.5" r="5.5" />
                                <path d="M12.5 12.5l5 5" />
                            </svg>
                        </button>
                    )}
                    <ThemeChoice />
                </div>
            </div>
        </header>
    );
}
