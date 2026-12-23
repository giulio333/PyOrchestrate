// The filters of the History page, kept in the address.
import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigationType, useSearchParams } from 'react-router';

export function useFilters() {
    const [params, setParams] = useSearchParams();
    // The same functions for ever, for rows that are not drawn again.
    const latest = useRef(setParams);
    useLayoutEffect(() => { latest.current = setParams; });
    // False when the filters are so already, which adds no entry to go back to.
    const set = useCallback((values: Record<string, string | null>, replace = false) => {
        // From the address itself: what is drawn may be a change behind it, and
        // writing from that would bring back a filter just taken off.
        const next = new URLSearchParams(window.location.search);
        const before = next.toString();
        for (const [key, value] of Object.entries(values)) {
            if (value) next.set(key, value);
            else next.delete(key);
        }
        if (next.toString() === before) return false;
        latest.current(next, { replace });
        return true;
    }, []);
    // Between quotes: this name, and not those that have it in them.
    const only = useCallback((agent: string) => set({ agent: `"${agent}"` }), [set]);
    return { agent: params.get('agent') ?? '', type: params.get('type'), set, only };
}

/**
 * What is written in the field of the agent. The address follows it a moment
 * later, so it is taken from there only when something else has changed that.
 */
export function useDraft(agent: string) {
    const { key } = useLocation();
    // Typing replaces the entry: everything else adds one or goes back to one.
    const typed = useNavigationType() === 'REPLACE';
    const [draft, setDraft] = useState(agent);
    const [at, setAt] = useState(key);
    if (at !== key) {
        setAt(key);
        if (!typed) setDraft(agent);
    }
    return [draft, setDraft] as const;
}
