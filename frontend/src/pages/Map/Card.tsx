// What a workload offers, beside it while it is pointed at.
import type { ClassesAnswer, Connections } from '../../api/types';
import { offeredBy, servicesOf } from '../offered';
import styles from './Map.module.css';
import type { NodeId } from './model';
import type { How } from './Nodes';
import type { Part } from './parts';

const WIDE = 340;

export function Card({ part, connections, classes, width, height, onPoint }: {
    part: Part;
    connections: Connections;
    classes: ClassesAnswer | undefined;
    width: number;
    height: number;
    onPoint: (id: NodeId | null, how: How, where?: string) => void;
}) {
    const { id, name, box, where, offers = [] } = part;
    const described = offeredBy(classes, name);
    const services = servicesOf(connections, name);
    // Beside it, or under it where there is no room. It touches it, to be reached. In the
    // list the next one is beside: there the card leaves the row in sight, and the pointer
    // goes through it to the others.
    const isListed = where === 'list';
    const beside = !isListed && box.x + box.width + WIDE <= width;
    const lower = box.y > height / 2;
    const place = {
        width: WIDE,
        left: beside ? box.x + box.width : Math.min(box.x, width - WIDE),
        ...(lower
            ? { bottom: height - (beside ? box.y + box.height : box.y) }
            : { top: beside ? box.y : box.y + box.height }),
    };
    return (
        <div className={`${styles.card} ${isListed ? styles.over : ''}`} style={place}
            onPointerEnter={({ clientX, clientY }) =>
                onPoint(id, 'pointer', `${clientX} ${clientY}`)}
            onPointerLeave={() => onPoint(null, 'pointer')}>
            <header className={styles.cardHead}>
                <p className={styles.cardTitle}>
                    {offers.length === 1 ? 'Capability' : 'Capabilities'}
                    <span className={styles.count}>{offers.length}</span>
                </p>
                <p className={styles.soft}>
                    {services.length
                        ? <>What others can call on <b>{services.join(' or ')}</b></>
                        : `${name} has no Service, so nobody can call them`}
                </p>
            </header>
            <ul className={styles.offered}>
                {offers.map(capability => {
                    const spec = described?.find(item => item.method.name === capability);
                    return (
                        <li key={capability}>
                            <code>{capability}()</code>
                            {spec?.side_effects && (
                                <span className={styles.effects}>Side effects</span>
                            )}
                            {spec?.description && <p>{spec.description}</p>}
                        </li>
                    );
                })}
            </ul>
        </div>
    );
}
