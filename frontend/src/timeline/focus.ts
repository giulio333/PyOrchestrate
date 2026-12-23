// The focus must not fall off the page when the line that has it leaves.
import { useLayoutEffect, useRef } from 'react';
import type { Run } from './runs';

interface Held {
    line: Element;
    row: string;
    /** The rows there were, to find the nearest one that is left. */
    rows: string[];
}

const rowsOf = (section: Element) =>
    [...section.querySelectorAll<HTMLElement>('[data-row]')]
        .filter(row => !row.closest('[inert]'));

const keysOf = (section: Element) => rowsOf(section).map(row => row.dataset.row!);

/** The row of before if it is still there, else the nearest one that is. */
function heir(held: Held, rows: HTMLElement[]): HTMLElement | undefined {
    const at = held.rows.indexOf(held.row);
    const far = (row: HTMLElement) => {
        const index = held.rows.indexOf(row.dataset.row!);
        return index < 0 ? Infinity : Math.abs(index - at);
    };
    return rows.sort((a, b) => far(a) - far(b))[0];
}

/**
 * Moves the focus to the most recent run of the same row, or of the nearest one,
 * and tells that nothing is read when there is no row left.
 */
export function useKeptFocus(onRead: (run: Run | null) => void) {
    const section = useRef<HTMLElement>(null);
    const held = useRef<Held | null>(null);
    useLayoutEffect(() => {
        const last = held.current;
        if (!last || (last.line.isConnected && !last.line.closest('[inert]'))) return;
        held.current = null;
        const next = heir(last, rowsOf(section.current!))
            ?.querySelector<HTMLElement>('button:last-of-type');
        if (next) next.focus({ preventScroll: true });
        else onRead(null);
    });
    // A line of a row, or the name over the rows: that one stands for the first.
    const focus = (line: Element) => {
        const own = line.closest<HTMLElement>('[data-row]');
        // Nothing is read on a name.
        if (!own) onRead(null);
        const row = (own ?? line.closest('[data-group]')?.querySelector<HTMLElement>('[data-row]'))
            ?.dataset.row;
        held.current = row === undefined
            ? null : { line, row, rows: keysOf(section.current!) };
    };
    const blur = () => {
        held.current = null;
        onRead(null);
    };
    return { section, focus, blur };
}
