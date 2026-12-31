// The map where a drawing does not fit: the workloads, with the same sentences, and what
// is not connected after the rest, as in the drawing.
import { Link } from 'react-router';
import { useKeptRange } from '../runsOfEngine';
import styles from './Map.module.css';
import type { MapModel } from './model';
import { PartMark } from './Nodes';
import { listedOf, type PartText, type Told, workloadPart } from './parts';
import { sentence } from './sentences';

function Item({ part, model, connections }: {
    part: PartText; model: MapModel; connections: Told['connections'];
}) {
    const { id, kind, name, more, href, mark, progress, bad, offers = [] } = part;
    const address = useKeptRange();
    const says = sentence(id, model, connections, connections.now);
    return (
        <li>
            {mark === undefined
                ? <span className={styles.noMark} /> : <PartMark mark={mark} progress={progress} />}
            <div className={styles.told}>
                <Link to={kind === 'workload' ? address(href!) : href!}>{name}</Link>
                <span className={`${styles.more} ${bad ? styles.bad : ''}`}>{more}</span>
                <p>{says.title}</p>
                {says.more && <p className={styles.soft}>{says.more}</p>}
                {offers.length > 0 && (
                    <p className={styles.soft}>
                        Capabilities: {offers.map(item => `${item}()`).join(', ')}
                    </p>
                )}
            </div>
        </li>
    );
}

/** The title of what nothing is declared to connect. */
export function AloneTitle({ count }: { count: number }) {
    return <h2 className={styles.aloneTitle}>Not connected <span>{count}</span></h2>;
}

export function List({ model, ...told }: Told & { model: MapModel }) {
    const items = (parts: PartText[]) => (
        <ul className={styles.list}>
            {parts.map(part => (
                <Item key={part.id} part={part} model={model} connections={told.connections} />
            ))}
        </ul>
    );
    const connected = model.rows.flatMap(({ workload }) =>
        (workload === null ? [] : [workloadPart(workload, told)]));
    return (
        <>
            {connected.length > 0 && items(connected)}
            {model.alone.length > 0 && (
                <section className={styles.aloneListed}>
                    <AloneTitle count={model.alone.length} />
                    {items(listedOf(model, told))}
                </section>
            )}
        </>
    );
}
