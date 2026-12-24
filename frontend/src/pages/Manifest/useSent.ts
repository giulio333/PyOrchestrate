// What a control holds between the moment it is used and the moment its value is taken.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { Build, Path } from './edits';
import { keyOf } from './fields';
import { useDraft } from './useDraft';

/**
 * A value given is held until its edit has been answered and drawn; not taken, it
 * stays with the reason, until another is or the one there was is given back.
 */
export function useKept(
    path: Path, value: string, build: (next: string) => Build, again?: string,
) {
    const { store, state } = useDraft();
    const key = keyOf(path);
    const refusal = state.refused[key];
    const [sent, setSent] = useState<{ value: string; ticket: number } | null>(null);
    const waiting = sent !== null && sent.ticket > state.answered;
    const held = waiting ? sent.value : refusal?.value ?? value;

    const forget = () => {
        setSent(null);
        store.dispatch({ type: 'forgotten', key });
    };
    /** Resolves to whether it was taken. */
    const give = async (next: string): Promise<boolean> => {
        // Only of what is drawn can it be said that nothing changes.
        if (next === value && store.isDrawn) {
            forget();
            return true;
        }
        const edit = build(next);
        setSent({ value: next, ticket: store.ticket });
        return store.edit(edit, { key, value: next, again });
    };
    /** Leaving a control whose value was not taken sends it again. */
    const leave = () => { if (refusal && !waiting) void give(held); };
    return { key, held, waiting, give, forget, leave, error: refusal?.detail };
}

/**
 * The text of a field. It is the field's own from the first key until it is left:
 * nothing that is read replaces it. Leaving it sends it, once, and only if it differs.
 */
export function useTyped(path: Path, value: string, build: (text: string) => Build) {
    const { store } = useDraft();
    const { key, held, give, leave: leaveHeld, error } = useKept(path, value, build);
    // `from` is what the field showed when the typing began.
    const [typed, setTyped] = useState<{ text: string; from: string } | null>(null);
    const text = typed?.text ?? held;
    const differs = typed !== null && typed.text !== typed.from;

    const change = (next: string) => {
        const from = typed?.from ?? text;
        setTyped({ text: next, from });
        store.dispatch({ type: 'typing', key, on: next !== from });
    };
    const leave = () => {
        setTyped(null);
        if (differs) void give(text);
        else leaveHeld();
    };

    // The page may go with the field in it, when the token is asked for again.
    const unsent = useRef<(() => void) | null>(null);
    useLayoutEffect(() => { unsent.current = differs ? leave : null; });
    useEffect(() => () => unsent.current?.(), []);

    return { text, change, leave, error, multiline: (error ? held : value).includes('\n') };
}
