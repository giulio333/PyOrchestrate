// Starting again a Job that has ended. It takes nothing away, so it is not asked twice.
import { useRef } from 'react';
import { useRerun } from '../api/queries';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { useHeadingAfter } from './focus';
import { refusal } from './workloadPage';
import styles from './Workload.module.css';

export function RunAgain({ name, live }: { name: string; live: boolean }) {
    const rerun = useRerun();
    // The new run is another workload: the reading that has it replaces the page.
    const accepted = rerun.isPending || rerun.isSuccess;
    // The control goes when running again is no longer allowed, maybe with the focus.
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box} className={styles.again}>
            <Button kind="main" wide blocked={!live || accepted} onClick={() => rerun.mutate(name)}>
                {accepted ? 'Starting' : 'Run again'}
            </Button>
            {rerun.error && (
                <div className={styles.refused}>
                    <Notice tone="bad">{refusal(rerun.error)}</Notice>
                </div>
            )}
        </div>
    );
}
