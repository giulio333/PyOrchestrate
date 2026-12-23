import { Link } from 'react-router';
import styles from './Header.module.css';
import { Mark } from './Mark';

export type PageName = 'Overview' | 'History' | 'Manifest';

export function Header({ current }: { current: PageName }) {
    const mark = (name: PageName) => (current === name ? 'page' : undefined);
    return (
        <header className={styles.header}>
            <Link className={styles.mark} to="/" aria-label="PyOrchestrate, overview">
                <Mark />
            </Link>
            <nav className={styles.pages} aria-label="Pages">
                <Link to="/" aria-current={mark('Overview')}>Overview</Link>
                <Link to="/history" aria-current={mark('History')}>History</Link>
                {/* Served apart from this application, so it loads as a page. */}
                <a href="/manifest">Manifest</a>
            </nav>
        </header>
    );
}
