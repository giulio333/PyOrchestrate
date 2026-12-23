// What a Deployment is configured with.
import { useQuery } from '@tanstack/react-query';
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
    const offline = error instanceof ApiError && error.kind === 'offline';
    // A refusal, for instance without the manifest extra, leaves the box out.
    const lines = data && (!error || offline) ? settingsOf(data, workload.name) : null;
    if (!lines) return null;
    return (
        <section aria-label="Settings">
            <h2 className={pages.heading}>Settings</h2>
            <dl className={styles.settings}>
                {lines.map(({ label, value, map }) => (
                    <div key={label}>
                        <dt>{label}</dt>
                        <dd>{value} {map && <Chip>{map}</Chip>}</dd>
                    </div>
                ))}
            </dl>
            <a className={styles.edit} href="/manifest">Edit in the manifest</a>
        </section>
    );
}
