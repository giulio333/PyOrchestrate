// The focus must not fall off the page when the line that has it leaves.
import { useLayoutEffect, useRef } from 'react';
import type { Run } from './runs';

interface Held {
    line: Element;
    row: string;
    /** The rows there are while the line is, to find the nearest one left. */
    rows: string[];
}

const rowsOf = (section: Element) =>
    [...section.querySelectorAll<HTMLElement>('[data-row]')]
        .filter(row => !row.closest('[inert]'));

/**
 * The row of a line, or the first one there is under a name, and the rows of
 * now. Under a name with none left, `before` is kept: undefined if there was none.
 */
function hold(section: Element, line: Element, before?: string): Held | null {
    const rows = rowsOf(section);
    const group = line.closest('[data-group]');
    const own = line.closest<HTMLElement>('[data-row]')
        ?? rows.find(row => row.closest('[data-group]') === group);
    const row = own?.dataset.row ?? before;
    return row === undefined ? null : { line, row, rows: rows.map(item => item.dataset.row!) };
}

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
        if (!last) return;
        if (last.line.isConnected && !last.line.closest('[inert]')) {
            // Rows may have come and gone since the focus did.
            held.current = hold(section.current!, last.line, last.row);
            return;
        }
        held.current = null;
        const next = heir(last, rowsOf(section.current!))
            ?.querySelector<HTMLElement>('button:last-of-type');
        if (next) next.focus({ preventScroll: true });
        else onRead(null);
    });
    // A line of a row, or the name over the rows: that one stands for the first.
    const focus = (line: Element) => {
        // Nothing is read on a name.
        if (!line.closest('[data-row]')) onRead(null);
        held.current = hold(section.current!, line);
    };
    const blur = () => {
        held.current = null;
        onRead(null);
    };
    return { section, focus, blur };
}
