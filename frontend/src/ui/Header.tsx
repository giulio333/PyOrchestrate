import type { ReactNode } from 'react';
import { Link } from 'react-router';
import styles from './Header.module.css';
import { Mark } from './Mark';
import { useReducedMotion } from './motion';
import { ThemeChoice } from './ThemeChoice';

export type PageName = 'Overview' | 'Map' | 'Agents' | 'History' | 'Logs' | 'Manifest';

export interface HeaderProps {
    current: PageName;
    /** Where the Overview is, with what of the address it keeps. */
    home?: string;
    /** Of the orchestrator; without it nothing is said about the connection. */
    address?: string;
    /** Set when the orchestrator stops answering. */
    lost?: boolean;
    /** What the orchestrator is at, in place of its address: nothing else is asked of it. */
    doing?: string;
    search?: ReactNode;
}

export function Header({ current, home = '/', address, lost, doing, search }: HeaderProps) {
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
                {(address || doing) && (
                    <div className={`${styles.link} ${lost ? styles.lost : ''}`}>
                        <span>{lost ? 'Not answering' : doing ?? address}</span>
                    </div>
                )}
                <ThemeChoice />
            </div>
        </header>
    );
}
