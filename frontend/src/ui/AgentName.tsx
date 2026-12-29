import styles from './AgentName.module.css';

// The last characters of a name are what tells the replicas apart.
const TAIL = 8;

// What a replica has after the name of its workload: 32 digits, of which the tail is kept.
const MIDDLE = /[0-9a-f]{24}(?=[0-9a-f]{8}$)/;

/** A name too wide for its place is cut in the middle, and a `short` one always is. */
export function AgentName({ name, short = false }: { name: string; short?: boolean }) {
    const shown = short ? name.replace(MIDDLE, '…') : name;
    // Too short to leave something before the dots.
    if (name.length <= TAIL + 4) return <span className={styles.name} title={name}>{name}</span>;
    return (
        <span className={`${styles.name} ${styles.cut}`} title={name}>
            <span>{shown.slice(0, -TAIL)}</span>
            <span>{shown.slice(-TAIL)}</span>
        </span>
    );
}
