// Running a Job that has no open run. It takes nothing away, so it is not asked twice.
import { useRef } from 'react';
import { useRunJob } from '../api/queries';
import { Button } from '../ui/Button';
import { Notice } from '../ui/Notice';
import { useHeadingAfter } from './focus';
import { refusal } from './workloadPage';
import styles from './Workload.module.css';

export function RunJob({ name, label, live }: { name: string; label: string; live: boolean }) {
    const run = useRunJob();
    // The new run is another workload: the reading that has it replaces the page.
    const accepted = run.isPending || run.isSuccess;
    // The control goes when running is no longer allowed, maybe with the focus.
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box} className={styles.again}>
            <Button kind="main" wide blocked={!live || accepted} onClick={() => run.mutate(name)}>
                {accepted ? 'Starting' : label}
            </Button>
            {run.error && (
                <div className={styles.refused}>
                    <Notice tone="bad">{refusal(run.error)}</Notice>
                </div>
            )}
        </div>
    );
}
