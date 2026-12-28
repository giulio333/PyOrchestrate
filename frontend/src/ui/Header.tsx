import type { ReactNode } from 'react';
import { Link } from 'react-router';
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

export function Header(props: HeaderProps) {
    const { current, home = '/', address, doing, search } = props;
    const mark = (name: PageName) => (current === name ? 'page' : undefined);
    const moves = !useReducedMotion();
    return (
        <header className={styles.header}>
            <Link className={styles.mark} to={home} viewTransition={moves} aria-label="PyOrchestrate, overview">
                <Mark />
            </Link>
            {search && <div className={styles.search}>{search}</div>}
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
                <ThemeChoice />
            </div>
        </header>
    );
}
