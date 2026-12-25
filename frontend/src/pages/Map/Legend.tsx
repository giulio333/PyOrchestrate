// The signs that are on the map now, and what they mean.
import styles from './Map.module.css';
import type { MapModel } from './model';

const SIGNS = [
    { sign: 'live', words: 'Calling now' },
    { sign: 'called', words: 'Has called' },
    { sign: 'possible', words: 'Can call, has not tried' },
    { sign: 'refused', words: 'Refused' },
    { sign: 'stem', words: 'Service of a workload' },
    { sign: 'values', words: 'Values from a ConfigMap' },
] as const;

function signsOf({ lines, rows }: MapModel): Set<string> {
    const seen = lines.filter(line => line.kind !== 'direct' || line.state === 'live');
    const found = new Set<string>(
        seen.map(line => (line.kind === 'values' ? 'values' : line.state)));
    if (rows.some(row => row.workload !== null && row.services.length)) found.add('stem');
    return found;
}

export function Legend({ model }: { model: MapModel }) {
    const found = signsOf(model);
    return (
        <ul className={styles.legend} aria-label="Signs">
            {SIGNS.filter(({ sign }) => found.has(sign)).map(({ sign, words }) => (
                <li key={sign}>
                    <svg width="40" height="12" aria-hidden="true">
                        {sign === 'stem' || sign === 'values'
                            ? <path className={styles[sign]} d="M2 6H38" />
                            : (
                                <path className={`${styles.line} ${styles[sign]}`} d="M2 6H28"
                                    markerEnd={`url(#sign-${sign})`} />
                            )}
                        {sign !== 'stem' && sign !== 'values'
                            && <Arrow id={`sign-${sign}`} state={sign} />}
                    </svg>
                    {words}
                </li>
            ))}
        </ul>
    );
}

/** The head of a line, for `markerEnd`. */
export function Arrow({ id, state }: { id: string; state: keyof typeof HEADS }) {
    return (
        <marker id={id} markerUnits="userSpaceOnUse" markerWidth="12" markerHeight="12"
            refX="1" refY="6" orient="auto">
            <path className={HEADS[state]} d="M0 1L11 6L0 11Z" />
        </marker>
    );
}

const HEADS = {
    live: styles.liveHead, called: styles.calledHead,
    possible: styles.possibleHead, refused: styles.refusedHead,
};
