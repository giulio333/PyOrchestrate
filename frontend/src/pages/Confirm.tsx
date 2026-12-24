// A question asked in the place of the button that raised it: the design system
// has no dialog.
import { type ReactNode, useEffect, useId, useRef } from 'react';
import { Button } from '../ui/Button';
import { useHeadingAfter } from './focus';
import styles from './Workload.module.css';

/** The focus goes to the way out, comes back, and survives the end of the control. */
function useFocus(asking: boolean) {
    const box = useRef<HTMLDivElement>(null);
    const asked = useRef(asking);
    useEffect(() => {
        if (asked.current === asking) return;
        asked.current = asking;
        const { activeElement, body } = document;
        // The question may close by itself, with the focus on another control.
        if (!asking && activeElement !== body && !box.current!.contains(activeElement)) return;
        const buttons = box.current!.querySelectorAll('button');
        buttons[buttons.length - 1]!.focus();
    }, [asking]);
    useHeadingAfter(box);
    return box;
}

export function Confirm({ asking, question, yes, no, blocked, onYes, onNo, children }: {
    asking: boolean;
    question: string;
    yes: string;
    no: string;
    blocked: boolean;
    onYes: () => void;
    onNo: () => void;
    /** The button that asks. */
    children: ReactNode;
}) {
    const box = useFocus(asking);
    const id = useId();
    return (
        <div ref={box} onKeyDown={event => { if (asking && event.key === 'Escape') onNo(); }}>
            {asking ? (
                <div className={styles.confirm} role="group" aria-labelledby={id}>
                    <p id={id}>{question}</p>
                    <Button kind="main" wide blocked={blocked} onClick={onYes}>{yes}</Button>
                    <Button kind="plain" wide onClick={onNo}>{no}</Button>
                </div>
            ) : children}
        </div>
    );
}
