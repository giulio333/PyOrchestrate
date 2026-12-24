import type { ReactNode } from 'react';
import { chooseTheme, type Theme, useTheme } from './theme';
import styles from './ThemeChoice.module.css';

const SIGNS: Record<Theme, ReactNode> = {
    system: (
        <>
            <circle cx="10" cy="10" r="7" />
            <path d="M10 3a7 7 0 0 1 0 14Z" className={styles.full} />
        </>
    ),
    light: (
        <>
            <circle cx="10" cy="10" r="3.5" />
            <path d="M10 1.5v1.5M10 17v1.5M1.5 10h1.5M17 10h1.5M4 4l1 1M15 15l1 1M16 4l-1 1M5 15l-1 1" />
        </>
    ),
    dark: <path d="M16.5 12A7 7 0 0 1 8 3.5A7 7 0 1 0 16.5 12Z" />,
};

/** The theme of the console: a sign, and the menu of the browser once it is pressed. */
export function ThemeChoice() {
    const theme = useTheme();
    return (
        <div className={styles.theme}>
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">{SIGNS[theme]}</svg>
            <select aria-label="Theme" title="Theme" value={theme}
                onChange={event => chooseTheme(event.target.value as Theme)}>
                <option value="system">System</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
            </select>
        </div>
    );
}
