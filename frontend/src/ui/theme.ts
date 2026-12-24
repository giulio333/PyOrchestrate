// The theme of every page: the one chosen in this browser, or that of the system.
import { useSyncExternalStore } from 'react';

export type Theme = 'system' | 'light' | 'dark';

const KEY = 'pyorchestrate-theme';
const listeners = new Set<() => void>();
let theme: Theme = 'system';

/** A browser may refuse to keep anything: the choice then lasts as long as the page. */
function kept(): Theme {
    try {
        const value = localStorage.getItem(KEY);
        return value === 'light' || value === 'dark' ? value : 'system';
    } catch {
        return 'system';
    }
}

function keep(chosen: Theme) {
    try {
        if (chosen === 'system') localStorage.removeItem(KEY);
        else localStorage.setItem(KEY, chosen);
    } catch {
        // As above.
    }
}

/** tokens.css reads the attribute; without it the system decides. */
function show(next: Theme) {
    theme = next;
    const { dataset } = document.documentElement;
    if (next === 'system') delete dataset.theme;
    else dataset.theme = next;
    for (const listener of listeners) listener();
}

/** To be called once, before anything is drawn. */
export function startTheme() {
    show(kept());
    // Chosen in another tab; without a key, all that was kept is gone.
    addEventListener('storage', ({ key }) => {
        if (key === KEY || key === null) show(kept());
    });
}

export function chooseTheme(next: Theme) {
    show(next);
    keep(next);
}

function subscribe(listener: () => void) {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
}

export const useTheme = () => useSyncExternalStore(subscribe, () => theme);
