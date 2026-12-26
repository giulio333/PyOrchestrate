// What a workload is configured with.
import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useState } from 'react';
import { Link } from 'react-router';
import { isOffline } from '../api/client';
import { settingsQuery } from '../api/queries';
import type { ClassEntry, Workload } from '../api/types';
import { Chip } from '../ui/Chip';
import { useReducedMotion } from '../ui/motion';
import { agentHref } from './Agents/words';
import pages from './Overview.module.css';
import { settingsOf } from './settingLines';
import styles from './Workload.module.css';

export function Settings({ instance, workload, agent, otherwise }: {
    instance: string;
    workload: Workload;
    /** The class of its agents, where it is known. */
    agent?: ClassEntry;
    /** What to show in their place where the settings cannot be read. */
    otherwise: ReactNode;
}) {
    const reduced = useReducedMotion();
    const { data, error } = useQuery(settingsQuery(instance, workload));
    // The last read stay while the next version is read, or gets no answer.
    const [last, setLast] = useState(data);
    if (data && data !== last) setLast(data);
    // A refusal is, for instance, that of a server without the manifest extra.
    const refused = error && !isOffline(error);
    const shown = refused ? undefined : data ?? last;
    const section = workload.workload_type === 'job' ? 'jobs' : 'deployments';
    const lines = shown ? settingsOf(shown, workload.name, section) : null;
    if (!lines) return refused || shown ? otherwise : null;
    return (
        <section aria-label="Settings">
            <h2 className={pages.heading}>Settings</h2>
            <dl className={styles.settings}>
                {lines.map(({ label, value, map }, at) => (
                    <div key={label}>
                        <dt>{label}</dt>
                        <dd>
                            {/* The agent is the first one; a setting may be called so too. */}
                            {agent && at === 0 ? (
                                <Link to={agentHref(agent.id)} viewTransition={!reduced}>
                                    {value}
                                </Link>
                            ) : value}
                            {map && <> <Chip>{map}</Chip></>}
                        </dd>
                    </div>
                ))}
            </dl>
            <Link className={styles.edit} to="/manifest">Edit in the manifest</Link>
        </section>
    );
}
