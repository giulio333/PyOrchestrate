// One capability: what goes in, what comes out, and how it is reached.
import type { ReactNode } from 'react';
import type { DescribedCapability } from '../api/types';
import { Chip } from '../ui/Chip';
import styles from './Capability.module.css';
import { signatureOf } from './schema';

/** `place` and `children` are what only one of the pages tells. */
export function Capability({ capability, addresses = [], place, last, children }: {
    capability: DescribedCapability;
    /** Of the Routes that open it: of a workload, not of its class. */
    addresses?: string[];
    place?: string;
    /** When it was last called and how that went, where it is known. */
    last?: string;
    children?: ReactNode;
}) {
    const { method, description, side_effects, timeout, input_schema, output_schema, errors = [] } =
        capability;
    // An orchestrator older than this console tells no schema: the signature is left.
    const pieces = input_schema && signatureOf(method.name, input_schema, output_schema);
    return (
        <li>
            <pre className={styles.code}>
                <code>
                    {pieces
                        ? pieces.map(([text, kind], i) => (
                            <span key={i} className={styles[kind]}>{text}</span>
                        ))
                        : `${method.name}${method.signature ?? ''} → ${method.returns ?? '?'}`}
                </code>
            </pre>
            <div className={styles.below}>
                <p>{description}</p>
                <span className={styles.traits}>
                    <span className={side_effects ? styles.effects : undefined}>
                        {side_effects ? 'Side effects' : 'No side effects'}
                    </span>
                    <span>{timeout} s</span>
                    {place && <span>{place}</span>}
                </span>
            </div>
            {errors.length > 0 && (
                <div className={styles.errors}>
                    <p>Expected errors</p>
                    <dl>
                        {errors.map(({ reason, description: meaning }) => (
                            <div key={reason}>
                                <dt>{reason}</dt>
                                {meaning && <dd>{meaning.split('\n\n')[0]}</dd>}
                            </div>
                        ))}
                    </dl>
                </div>
            )}
            {children && <div className={styles.extra}>{children}</div>}
            {(addresses.length > 0 || last) && (
                <div className={styles.foot}>
                    {addresses.map(address => <Chip key={address}>HTTP {address}</Chip>)}
                    {last && <span className={styles.traits}>{last}</span>}
                </div>
            )}
        </li>
    );
}
