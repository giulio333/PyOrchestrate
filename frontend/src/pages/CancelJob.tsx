// Stopping a Job for good, which is asked twice.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useCancel } from '../api/queries';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { focusHeading } from './focus';
import { refusal } from './workloadPage';
import styles from './Workload.module.css';

/** The focus goes to "Keep it", comes back, and survives the end of the control. */
function useFocus(asking: boolean) {
    const box = useRef<HTMLDivElement>(null);
    const asked = useRef(asking);
    useEffect(() => {
        if (asked.current === asking) return;
        asked.current = asking;
        const buttons = box.current!.querySelectorAll('button');
        buttons[buttons.length - 1]!.focus();
    }, [asking]);
    useLayoutEffect(() => {
        const element = box.current!;
        return () => { if (element.contains(document.activeElement)) focusHeading(); };
    }, []);
    return box;
}

export function CancelJob({ name, live }: { name: string; live: boolean }) {
    const [asking, setAsking] = useState(false);
    const cancel = useCancel();
    const box = useFocus(asking);
    // Accepted is not done: the result comes with the readings.
    const accepted = cancel.isPending || cancel.isSuccess;
    const confirm = () => { setAsking(false); cancel.mutate(name); };
    return (
        <div ref={box} onKeyDown={event => { if (event.key === 'Escape') setAsking(false); }}>
            {asking ? (
                <div className={styles.confirm} role="group" aria-labelledby="cancel-question">
                    <p id="cancel-question">Cancel {name}? It will not run again.</p>
                    <Button kind="main" wide blocked={!live} onClick={confirm}>
                        Cancel {name}
                    </Button>
                    <Button kind="plain" wide onClick={() => setAsking(false)}>Keep it</Button>
                </div>
            ) : (
                <Button wide blocked={!live || accepted}
                    onClick={() => { cancel.reset(); setAsking(true); }}>
                    {accepted ? 'Cancelling' : 'Cancel'}
                </Button>
            )}
            {cancel.error && (
                <div className={styles.refused}>
                    <Notice tone="bad">{refusal(cancel.error)}</Notice>
                </div>
            )}
        </div>
    );
}
