// The signs that are on the map now, and what they mean.
import styles from './Map.module.css';
import { isQuiet, type Look, lookOf, type MapModel, type Trouble } from './model';

const SIGNS = [
    { sign: 'live', words: 'Calling now' },
    { sign: 'called', words: 'Has called' },
    { sign: 'possible', words: 'Can call, has not tried' },
    { sign: 'failed', words: 'Failed in the last 5 minutes' },
    { sign: 'expected', words: 'Expected error in the last 5 minutes' },
    { sign: 'refused', words: 'Refused' },
    { sign: 'stem', words: 'Service of a workload' },
    { sign: 'values', words: 'Values from a ConfigMap' },
] as const;

function signsOf({ lines, rows }: MapModel): Set<string> {
    const seen = lines.filter(line => !isQuiet(line));
    const found = new Set<string>(seen.flatMap(line => (
        line.kind === 'values' ? ['values'] : [lookOf(line), line.trouble?.kind ?? []].flat())));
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
                            && <Arrow id={`sign-${sign}`} look={sign} />}
                    </svg>
                    {(sign === 'failed' || sign === 'expected') && <Mark kind={sign} />}
                    {words}
                </li>
            ))}
        </ul>
    );
}

/** Says by its shape too that calls ended with an error, and how many. */
export function Mark({ kind, count }: { kind: Trouble['kind']; count?: number }) {
    return (
        <span className={`${styles.mark} ${styles[`${kind}Mark`]}`} aria-hidden="true">
            {kind === 'failed' ? '✕' : '!'}{count !== undefined && ` ${count}`}
        </span>
    );
}

/** The head of a line, for `markerEnd`. */
export function Arrow({ id, look }: { id: string; look: Look }) {
    return (
        <marker id={id} markerUnits="userSpaceOnUse" markerWidth="12" markerHeight="12"
            refX="1" refY="6" orient="auto">
            <path className={styles[`${look}Head`]} d="M0 1L11 6L0 11Z" />
        </marker>
    );
}
