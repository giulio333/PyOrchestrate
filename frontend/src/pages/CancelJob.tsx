// Stopping a Job for good, which is asked twice.
import { useState } from 'react';
import { useCancel } from '../api/queries';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { Confirm } from './Confirm';
import { refusal } from './workloadPage';
import styles from './Workload.module.css';

export function CancelJob({ name, live }: { name: string; live: boolean }) {
    const [asking, setAsking] = useState(false);
    const cancel = useCancel();
    // Accepted is not done: the result comes with the readings.
    const accepted = cancel.isPending || cancel.isSuccess;
    const confirm = () => { setAsking(false); cancel.mutate(name); };
    return (
        <div>
            <Confirm asking={asking} question={`Cancel ${name}? It will not run again.`}
                yes={`Cancel ${name}`} no="Keep it" blocked={!live}
                onYes={confirm} onNo={() => setAsking(false)}>
                <Button wide blocked={!live || accepted}
                    onClick={() => { cancel.reset(); setAsking(true); }}>
                    {accepted ? 'Cancelling' : 'Cancel'}
                </Button>
            </Confirm>
            {cancel.error && (
                <div className={styles.refused}>
                    <Notice tone="bad">{refusal(cancel.error)}</Notice>
                </div>
            )}
        </div>
    );
}
