// What a control shows between the moment it is used and the answer of the server.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { Build, Path } from './edits';
import { keyOf } from './fields';
import { useDraft } from './useDraft';

/** A value chosen, shown until the edit it makes has been answered and drawn. */
export function useSent<T>(value: T): [T, (next: T, build: Build) => Promise<boolean>] {
    const { store, state } = useDraft();
    const [own, setOwn] = useState<{ value: T; ticket: number } | null>(null);
    const shown = own && own.ticket > state.answered ? own.value : value;
    const send = (next: T, build: Build) => {
        setOwn({ value: next, ticket: store.ticket });
        return store.edit(build);
    };
    return [shown, send];
}

interface Typed {
    text: string;
    /** What the field showed when the typing began. */
    from: string;
    /** Set once it is sent. */
    ticket?: number;
}

/**
 * The text of a field. It is the field's own from the first key until it is left:
 * nothing that is read replaces it. Leaving it sends it, once, and only if it differs.
 */
export function useTyped(path: Path, value: string, build: (text: string) => Build) {
    const { store, state } = useDraft();
    const key = keyOf(path);
    const refusal = state.refused[key];
    const [own, setOwn] = useState<Typed | null>(null);
    const typing = own && own.ticket === undefined ? own : null;
    const sent = own?.ticket !== undefined && own.ticket > state.answered ? own : null;
    const text = (typing ?? sent)?.text ?? refusal?.value ?? value;

    const change = (next: string) => {
        const from = typing ? typing.from : text;
        setOwn({ text: next, from });
        store.dispatch({ type: 'typing', key, on: next !== from });
    };
    const send = () => store.edit(build(text), { key, value: text });
    const leave = () => {
        const differs = typing !== null && typing.text !== typing.from;
        if (!differs && !refusal) return setOwn(sent);
        // With an edit of this field on its way, `value` is not what it will be.
        if (text === value && !store.state.pending) {
            setOwn(null);
            store.dispatch({ type: 'typing', key, on: false });
            store.dispatch({ type: 'forgotten', key });
            return;
        }
        setOwn({ text, from: text, ticket: store.ticket });
        void send();
    };

    // The page may go with the field in it, when the token is asked for again.
    const unsent = useRef<(() => void) | null>(null);
    useLayoutEffect(() => {
        unsent.current = typing && typing.text !== typing.from ? () => void send() : null;
    });
    useEffect(() => () => unsent.current?.(), []);

    return { text, change, leave, error: refusal?.detail, multiline: (refusal?.value ?? value).includes('\n') };
}
