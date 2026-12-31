// The map where a drawing does not fit: the workloads, with the same sentences.
import { Link } from 'react-router';
import { useKeptRange } from '../runsOfEngine';
import styles from './Map.module.css';
import type { MapModel } from './model';
import { PartMark } from './Nodes';
import { type Told, workloadPart } from './parts';
import { sentence } from './sentences';

export function List({ model, ...told }: Told & { model: MapModel }) {
    const address = useKeptRange();
    const { connections } = told;
    return (
        <ul className={styles.list}>
            {model.rows.flatMap(({ workload }) => {
                if (workload === null) return [];
                const {
                    id, name, more, href, mark, progress, bad, offers = [],
                } = workloadPart(workload, told);
                const says = sentence(id, model, connections, connections.now);
                return [(
                    <li key={id}>
                        <PartMark mark={mark} progress={progress} />
                        <div className={styles.told}>
                            <Link to={address(href!)}>{name}</Link>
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
                )];
            })}
        </ul>
    );
}
