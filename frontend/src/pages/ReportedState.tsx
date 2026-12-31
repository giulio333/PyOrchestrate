// What the agents of a workload say of their own work, under its replicas.
import { Link } from 'react-router';
import type { EngineState } from '../api/state';
import type { ReportedReplica, Workload } from '../api/types';
import { AgentName } from '../ui/AgentName';
import { Explained } from '../ui/Explained';
import { logsHref } from './Logs/filters';
import pages from './Overview.module.css';
import { cellOf, type Column, columnsOf, isFigure, saidAt } from './reported';
import styles from './Workload.module.css';

// A longer one goes on more lines: a figure, or a word or two, never does.
const LINE = 24;
// With no more fields than this the columns are those of the replicas, above.
const ALIGNED = 3;

function Cell({ replica, name, figure }: {
    replica: ReportedReplica; name: string; figure: boolean;
}) {
    const text = cellOf(replica, name);
    const style = replica.values[name] === null ? styles.soft
        : text.length > LINE ? styles.long : '';
    return <td className={`${style} ${figure ? styles.figure : ''}`}>{text}</td>;
}

function Said({ replica, columns, figures, now }: {
    replica: ReportedReplica; columns: Column[]; figures: Set<string>; now: number;
}) {
    const { agent } = replica;
    return (
        <tr>
            {/* The two halves of a cut name would be read as two words. */}
            <th scope="row" aria-label={agent}>
                <span className={styles.agent}>
                    <Link to={logsHref({ agent })} aria-label={`Logs of ${agent}`}>
                        <AgentName name={agent} short />
                    </Link>
                </span>
            </th>
            {columns.map(({ name }) => (
                <Cell key={name} replica={replica} name={name} figure={figures.has(name)} />
            ))}
            <td className={styles.soft}>{saidAt(replica, now)}</td>
        </tr>
    );
}

export function ReportedState({ workload, data }: { workload: Workload; data: EngineState }) {
    const { reported, clock } = data;
    if (!reported) return null;
    const refusal = 'refusal' in reported ? reported.refusal : null;
    const replicas = 'state' in reported
        ? reported.state.replicas.filter(item => item.workload === workload.name) : [];
    // Most agents report nothing: there is no section for them.
    if (refusal === null && !replicas.length) return null;
    const columns = columnsOf(replicas);
    const figures = new Set(
        columns.map(({ name }) => name).filter(name => isFigure(replicas, name)));
    return (
        <section className={styles.replicas} aria-labelledby="reported-state">
            <h2 id="reported-state" className={pages.heading}>Reported state</h2>
            {refusal === null && (
                <p className={styles.about}>What the agents say of their own work.</p>
            )}
            {refusal !== null ? <p className={styles.why}>{refusal}</p> : (
                <div className={styles.scroll}>
                    <table aria-labelledby="reported-state" className={columns.length > ALIGNED
                        ? styles.state : `${styles.state} ${styles.aligned}`}>
                        <thead>
                            <tr>
                                <th scope="col">Name</th>
                                {columns.map(({ name, description }) => (
                                    <th key={name} scope="col"
                                        className={figures.has(name) ? styles.figure : undefined}>
                                        {description
                                            ? <Explained meaning={description}>{name}</Explained>
                                            : name}
                                    </th>
                                ))}
                                <th scope="col">Reported</th>
                            </tr>
                        </thead>
                        <tbody>
                            {replicas.map(item => (
                                <Said key={item.agent} replica={item} columns={columns}
                                    figures={figures} now={clock.engine} />
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </section>
    );
}
