// What a Deployment is configured with.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router';
import { ApiError } from '../api/client';
import { manifestQuery } from '../api/queries';
import type { Workload } from '../api/types';
import { Chip } from '../ui/Chip';
import pages from './Overview.module.css';
import { settingsOf } from './settingLines';
import styles from './Workload.module.css';

export function Settings({ instance, workload }: { instance: string; workload: Workload }) {
    const { data, error } = useQuery(
        manifestQuery(instance, workload.name, workload.spec_version));
    // The last read stay while the next version is read, or gets no answer.
    const [last, setLast] = useState(data);
    if (data && data !== last) setLast(data);
    const offline = error instanceof ApiError && error.kind === 'offline';
    // A refusal, for instance without the manifest extra, leaves the box out.
    const shown = !error || offline ? data ?? last : undefined;
    const lines = shown ? settingsOf(shown, workload.name) : null;
    if (!lines) return null;
    return (
        <section aria-label="Settings">
            <h2 className={pages.heading}>Settings</h2>
            <dl className={styles.settings}>
                {lines.map(({ label, value, map }) => (
                    <div key={label}>
                        <dt>{label}</dt>
                        <dd>{value}{map && <> <Chip>{map}</Chip></>}</dd>
                    </div>
                ))}
            </dl>
            <Link className={styles.edit} to="/manifest">Edit in the manifest</Link>
        </section>
    );
}
