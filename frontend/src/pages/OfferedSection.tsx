// The capabilities of a workload on its page: how they are reached, and if they are used.
import { useClasses, useConsoleInfo } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { listed } from './Agents/words';
import { Capability } from './Capability';
import cards from './Capability.module.css';
import { ago } from './Map/sentences';
import { offeredBy, servicesOf, useOf } from './offered';
import pages from './Overview.module.css';
import { TryIt } from './TryIt';
import styles from './Workload.module.css';

export function Offered({ data, workload }: { data: EngineState; workload: Workload }) {
    const offered = offeredBy(useClasses(data).data, workload.name);
    const info = useConsoleInfo().data;
    if (!offered?.length) return null;
    // Without the permission to read them, only what the class says is told.
    const connections = data.connections && 'state' in data.connections
        ? data.connections.state : null;
    const services = connections && servicesOf(connections, workload.name);
    return (
        <section className={styles.offered} aria-labelledby="capabilities">
            <h2 id="capabilities" className={pages.heading}>Capabilities</h2>
            {services && (
                <p className={styles.via}>
                    {services.length
                        ? `Service ${listed(services)}`
                        : 'No Service, so nobody can call them'}
                </p>
            )}
            <ul className={cards.list}>
                {offered.map(capability => {
                    const name = capability.method.name;
                    const use = connections && useOf(connections, workload.name, name);
                    return (
                        <Capability key={name} capability={capability}
                            addresses={use?.addresses ?? []}
                            last={use ? use.last === null
                                ? 'Never called'
                                : `Called ${ago(use.last, connections.now).toLowerCase()}`
                                : undefined}>
                            {services && services.length > 0 && info?.can_invoke && (
                                capability.side_effects && !info.can_invoke_side_effects
                                    ? (
                                        <p className={styles.via}>
                                            To call it from here, allow invoke-control.
                                        </p>
                                    )
                                    : <TryIt capability={capability} service={services[0]!} />
                            )}
                        </Capability>
                    );
                })}
            </ul>
        </section>
    );
}
