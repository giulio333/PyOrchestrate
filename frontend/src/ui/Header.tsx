import type { ReactNode } from 'react';
import { Link } from 'react-router';
import styles from './Header.module.css';
import { Mark } from './Mark';
import { useReducedMotion } from './motion';

export type PageName = 'Overview' | 'History' | 'Manifest';

export interface HeaderProps {
    current: PageName;
    /** Where the Overview is, with what of the address it keeps. */
    home?: string;
    /** Of the orchestrator; without it nothing is said about the connection. */
    address?: string;
    /** Set when the orchestrator stops answering. */
    lost?: boolean;
    search?: ReactNode;
}

export function Header({ current, home = '/', address, lost, search }: HeaderProps) {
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
                <Link to="/history" aria-current={mark('History')}>History</Link>
                {/* Served apart from this application, so it loads as a page. */}
                <a href="/manifest">Manifest</a>
            </nav>
            {address && (
                <div className={`${styles.link} ${lost ? styles.lost : ''}`}>
                    <span>{lost ? 'Not answering' : address}</span>
                </div>
            )}
        </header>
    );
}
