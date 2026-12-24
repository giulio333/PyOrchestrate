// The filters of the History page, kept in the address.
import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigationType, useSearchParams } from 'react-router';

/** What happened, in sentences, or every event as it was recorded. */
export type View = 'happened' | 'all';

/** Only the events recorded have a type: asked for one, it is them. */
export function viewOf(params: URLSearchParams): View {
    return params.get('view') === 'all' || params.has('type') ? 'all' : 'happened';
}

/**
 * The address with those values, null for none. It stays in the view it was in,
 * unless `view` is among them; the type goes with the view that has it.
 */
export function change(
    before: URLSearchParams, values: Record<string, string | null>,
): URLSearchParams {
    const next = new URLSearchParams(before);
    const { view, ...others } = values;
    for (const [key, value] of Object.entries(others)) {
        if (value) next.set(key, value);
        else next.delete(key);
    }
    if (view === undefined ? viewOf(before) === 'all' : view === 'all') {
        if (viewOf(next) !== 'all') next.set('view', 'all');
    } else {
        next.delete('view');
        next.delete('type');
    }
    return next;
}

export function useFilters() {
    const [params, setParams] = useSearchParams();
    // The same functions for ever, for rows that are not drawn again.
    const latest = useRef(setParams);
    useLayoutEffect(() => { latest.current = setParams; });
    // False when the filters are so already, which adds no entry to go back to.
    const set = useCallback((values: Record<string, string | null>, replace = false) => {
        // From the address itself: what is drawn may be a change behind it, and
        // writing from that would bring back a filter just taken off.
        const before = new URLSearchParams(window.location.search);
        const next = change(before, values);
        if (next.toString() === before.toString()) return false;
        latest.current(next, { replace });
        return true;
    }, []);
    // Between quotes: this name, and not those that have it in them. Agents have a
    // name only among the events recorded.
    const only = useCallback(
        (agent: string) => set({ view: 'all', agent: `"${agent}"` }), [set]);
    return {
        view: viewOf(params), agent: params.get('agent') ?? '', type: params.get('type') || null,
        set, only,
    };
}

/**
 * What is written in the field of the name. The address follows it a moment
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
