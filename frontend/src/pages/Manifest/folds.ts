// Which resources are open. They are all one line until a person opens them, or
// something in them is to be seen. Nothing closes by itself.
import { createContext, type RefObject, useContext, useLayoutEffect, useMemo, useState } from 'react';
import { flushSync } from 'react-dom';
import { shift, trim } from '../stillRow';
import type { DraftState } from './draft';
import type { Path } from './edits';
import { ownerOf, type Part, type Sign } from './entries';

type Signs = ReadonlyMap<string, Sign | undefined>;

/** What the page showed last, for telling what is new. */
export interface Seen {
    refused: DraftState['refused'];
    /** How many edits of the form had been answered. */
    answered: number;
    /** Of every resource there was. */
    signs: Signs;
}

/** What has to be open by now: where a value was just refused, and what the form just added. */
export function opening(before: Seen, now: Seen): string[] {
    const refused = Object.entries(now.refused)
        // Left once more, a field sends the same value again: that is no news.
        .filter(([key, { value }]) => before.refused[key]?.value !== value)
        .map(([key]) => ownerOf(JSON.parse(key) as Path));
    // What is written in the YAML, or applied elsewhere, comes with no answer to an edit.
    const added = now.answered === before.answered ? [] : [...now.signs]
        .filter(([place, sign]) => sign && !before.signs.has(place)).map(([place]) => place);
    return [...refused, ...added];
}

const placesIn = ({ signs }: Seen) => [...signs.keys()].join('\n');
const isSame = (one: Seen, other: Seen) => one.refused === other.refused
    && one.answered === other.answered && placesIn(one) === placesIn(other);

type Open = ReadonlySet<string>;

/** While drawing, for what opens to be drawn with what made it open: the page is held still then. */
function useOpen({ refused, answered }: DraftState, signs: Signs) {
    const [open, setOpen] = useState<Open>(() => new Set());
    const [seen, setSeen] = useState<Seen>(() => ({ refused: {}, answered, signs: new Map() }));
    const now = { refused, answered, signs };
    if (!isSame(seen, now)) {
        setSeen(now);
        const found = opening(seen, now).filter(place => !open.has(place));
        if (found.length) setOpen(new Set([...open, ...found]));
    }
    return [open, setOpen] as const;
}

interface Folds {
    open: Open;
    signs: Signs;
    /** `pressed` stays where it is on the screen. */
    toggle: (place: string, pressed: HTMLElement) => void;
}

export const FoldsOf = createContext<Folds | null>(null);

/** Of the resource at `place`. */
export function useFold(place: string) {
    const { open, signs, toggle } = useContext(FoldsOf)!;
    return {
        isOpen: open.has(place), sign: signs.get(place),
        toggle: (pressed: HTMLElement) => toggle(place, pressed),
    };
}

export function useFolds(state: DraftState, parts: Part[], page: RefObject<HTMLElement | null>) {
    const signs = useMemo(() => new Map(parts.flatMap(({ entries }) =>
        entries.map(({ key, sign }) => [key, sign] as const))), [parts]);
    const [open, setOpen] = useOpen(state, signs);
    // Closed at the end of the page, a resource leaves it too short to stay where it is.
    useLayoutEffect(() => trim(page.current!));
    const folds = useMemo((): Folds => ({
        open, signs,
        toggle: (place, pressed) => {
            const { top } = pressed.getBoundingClientRect();
            flushSync(() => setOpen(now => {
                const next = new Set(now);
                if (!next.delete(place)) next.add(place);
                return next;
            }));
            shift(page.current!, pressed.getBoundingClientRect().top - top);
        },
    }), [open, setOpen, signs, page]);
    return {
        folds,
        /** Drawn open by the time it returns, for what comes next to find it as high as it is. */
        reveal: (place: string) => {
            // Not from an effect, which can only ask for what is open already.
            if (!open.has(place)) flushSync(() => setOpen(now => new Set([...now, place])));
        },
    };
}
