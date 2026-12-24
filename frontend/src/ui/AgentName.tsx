import styles from './AgentName.module.css';

// The last characters of a name are what tells the replicas apart.
const TAIL = 8;

/** A name too wide for its place is cut in the middle. */
export function AgentName({ name }: { name: string }) {
    // Too short to leave something before the dots.
    if (name.length <= TAIL + 4) return <span className={styles.name} title={name}>{name}</span>;
    return (
        <span className={`${styles.name} ${styles.cut}`} title={name}>
            <span>{name.slice(0, -TAIL)}</span>
            <span>{name.slice(-TAIL)}</span>
        </span>
    );
}
