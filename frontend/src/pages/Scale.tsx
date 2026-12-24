// How many replicas a Deployment should have. Nothing happens before the press.
import { useRef, useState } from 'react';
import { useScale } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { Stepper } from '../ui/Stepper';
import { Confirm } from './Confirm';
import { useHeadingAfter } from './focus';
import { settled } from './headline';
import { refusal, type ScaleView, scaleView, zeroQuestion } from './workloadPage';
import styles from './Workload.module.css';

interface Asked {
    target: number;
    /** When the answer came, on the clock of the readings. */
    answered: number | null;
}

/** What was chosen and sent, until the readings have caught up with it. */
function useScaling(workload: Workload, readAt: number) {
    const [chosen, setChosen] = useState<number | null>(null);
    const [asked, setAsked] = useState<Asked | null>(null);
    const scale = useScale();
    const read = asked?.answered != null && readAt > asked.answered;
    if (chosen !== null && (read || chosen === workload.desired_replicas)) setChosen(null);
    if (read && settled(workload)) setAsked(null);
    const choose = (value: number) => {
        scale.reset();
        setAsked(null);
        setChosen(value);
    };
    const send = (target: number) => {
        setAsked({ target, answered: null });
        scale.mutate({ name: workload.name, replicas: target }, {
            onSuccess: () => setAsked({ target, answered: performance.now() }),
            onError: () => { setAsked(null); setChosen(null); },
        });
    };
    const sent = asked && { target: asked.target, read };
    return { chosen, sent, choose, send, busy: scale.isPending, error: scale.error };
}

/** The button that sends the choice. None of the replicas is asked for twice. */
function Send({ view, question, still, onSend }: {
    view: ScaleView; question: string; still: boolean; onSend: (target: number) => void;
}) {
    const [asking, setAsking] = useState(false);
    const { value, ready, label } = view;
    // Another choice, or a reading, has taken away what was asked about.
    if (asking && (value !== 0 || !ready)) setAsking(false);
    return (
        <Confirm asking={asking} question={question} yes="Scale to 0" no="Keep them"
            blocked={still} onNo={() => setAsking(false)}
            onYes={() => { setAsking(false); onSend(0); }}>
            <Button kind="main" wide blocked={still || !ready}
                onClick={() => (value === 0 ? setAsking(true) : onSend(value))}>
                {label}
            </Button>
        </Confirm>
    );
}

export function Scale({ workload, data, live }: {
    workload: Workload; data: EngineState; live: boolean;
}) {
    const { chosen, sent, choose, send, busy, error } = useScaling(workload, data.clock.local);
    const { workloads, slots } = data;
    const view = scaleView({ workload, workloads, slots, chosen, sent });
    const { value, max } = view;
    const still = !live || busy;
    // The control goes when scaling is no longer allowed, maybe with the focus.
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box}>
            <div className={styles.stepper}>
                <Stepper label="Replicas" value={value} onChange={choose}
                    min={still ? value : 0} max={still ? value : max}
                    unit={value === 1 ? 'replica' : 'replicas'} />
            </div>
            <Send view={view} question={zeroQuestion(workload, workloads)} still={still}
                onSend={send} />
            {error && (
                <div className={styles.refused}>
                    <Notice tone="bad">{refusal(error)}</Notice>
                </div>
            )}
            <p className={styles.free}>{view.left}</p>
        </div>
    );
}
