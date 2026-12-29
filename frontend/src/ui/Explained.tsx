// A word that says what it means under the pointer, on focus or at a tap.
import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import styles from './Explained.module.css';

// From the word, and from the sides of the window.
const GAP = 8;
const MARGIN = 16;

/** Above the word, inside the window: a table that scrolls would cut it. */
function place(word: HTMLElement, bubble: HTMLElement) {
    const { left, top } = word.getBoundingClientRect();
    const last = document.documentElement.clientWidth - bubble.offsetWidth - MARGIN;
    bubble.style.left = `${Math.max(MARGIN, Math.min(left, last))}px`;
    bubble.style.top = `${top - bubble.offsetHeight - GAP}px`;
}

export function Explained({ meaning, children }: { meaning: string; children: ReactNode }) {
    const id = useId();
    const word = useRef<HTMLButtonElement>(null);
    const bubble = useRef<HTMLSpanElement>(null);
    const [open, setOpen] = useState(false);
    const show = () => {
        bubble.current!.showPopover();
        place(word.current!, bubble.current!);
    };
    const hide = () => bubble.current!.hidePopover();
    useEffect(() => {
        if (!open) return;
        const follow = () => place(word.current!, bubble.current!);
        addEventListener('scroll', follow, true);
        addEventListener('resize', follow);
        return () => {
            removeEventListener('scroll', follow, true);
            removeEventListener('resize', follow);
        };
    }, [open]);
    return (
        // Around both: the pointer may go on the text, to read or select it.
        <span className={styles.explained}
            onPointerEnter={event => { if (event.pointerType === 'mouse') show(); }}
            onPointerLeave={event => { if (event.pointerType === 'mouse') hide(); }}>
            <button ref={word} type="button" className={styles.word} aria-describedby={id}
                onFocus={show} onBlur={hide} onClick={show}>
                {children}
            </button>
            {/* "auto": Escape and a press elsewhere close it, and only one is open. */}
            <span ref={bubble} id={id} role="tooltip" popover="auto" className={styles.meaning}
                onToggle={event => setOpen(event.newState === 'open')}>
                {meaning}
            </span>
        </span>
    );
}
