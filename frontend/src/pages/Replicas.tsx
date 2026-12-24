// The agents of a workload that run now.
import { Link } from 'react-router';
import type { EngineState } from '../api/state';
import type { Agent, AgentStats, Workload } from '../api/types';
import type { Run } from '../timeline/runs';
import { AgentName } from '../ui/AgentName';
import { Chip } from '../ui/Chip';
import { duration } from '../ui/format';
import { logsHref } from './Logs/filters';
import pages from './Overview.module.css';
import styles from './Workload.module.css';

/** Cells stay empty until the statistics are read: nothing is assumed. */
function measures(stats: AgentStats | undefined) {
    if (!stats?.alive) return ['', '', ''];
    const { pid, cpu_percent: cpu, memory_mb: memory } = stats;
    return [
        pid === null ? 'Thread' : String(pid),
        cpu === null ? 'Not measured' : `${cpu.toFixed(1)}%`,
        memory === null ? 'Not measured' : `${memory.toFixed(1)} MB`,
    ];
}

function Replica({ agent, stats, run, workload, now }: {
    agent: Agent; stats?: AgentStats; run?: Run; workload: Workload; now: number;
}) {
    const [process, cpu, memory] = measures(stats);
    const older = agent.revision !== null && agent.revision < workload.template_revision;
    // From the start of its run, else as the orchestrator puts it.
    const uptime = run?.from != null ? duration(now - run.from) : stats?.uptime;
    return (
        <tr>
            {/* The two halves of a cut name would be read as two words. */}
            <th scope="row" aria-label={older
                ? `${agent.agent_name} Revision ${agent.revision}` : agent.agent_name}>
                <span className={styles.agent}>
                    <Link to={logsHref({ agent: agent.agent_name })}
                        aria-label={`Logs of ${agent.agent_name}`}>
                        <AgentName name={agent.agent_name} />
                    </Link>
                    {older && <Chip>Revision {agent.revision}</Chip>}
                </span>
            </th>
            <td>{process}</td>
            <td>{uptime}</td>
            <td>{cpu}</td>
            <td>{memory}</td>
        </tr>
    );
}

export function Replicas({ workload, data, runs }: {
    workload: Workload; data: EngineState; runs: Run[];
}) {
    const alive = data.agents.filter(agent => agent.alive && agent.workload === workload.name);
    if (!alive.length) return null;
    const title = workload.workload_type === 'job' ? 'Running now' : 'Replicas';
    return (
        <section className={styles.replicas}>
            <h2 id="replicas" className={pages.heading}>{title}</h2>
            <div className={styles.scroll}>
                <table aria-labelledby="replicas">
                    <thead>
                        <tr>
                            {['Name', 'Process', 'Uptime', 'CPU', 'Memory'].map(column => (
                                <th key={column} scope="col">{column}</th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {alive.map(agent => (
                            <Replica key={agent.agent_name} agent={agent} workload={workload}
                                now={data.clock.engine}
                                stats={data.stats?.find(item => item.name === agent.agent_name)}
                                run={runs.find(item =>
                                    item.agent === agent.agent_name && item.to === null)} />
                        ))}
                    </tbody>
                </table>
            </div>
            {data.statsRefused && (
                <p className={styles.why}>
                    The orchestrator does not allow stats: add it to its command permissions
                    to see processes, CPU and memory.
                </p>
            )}
        </section>
    );
}
