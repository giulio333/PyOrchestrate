import styles from './ChangeRow.module.css';
import { Chip } from './Chip';
import hidden from './hidden.module.css';

export interface ChangeRowProps {
    name: string;
    field?: string;
    before?: string;
    after: string;
    /** What the change does to what is running, from the preview. */
    effect?: string;
}

export function ChangeRow({ name, field, before, after, effect }: ChangeRowProps) {
    return (
        <div className={styles.change}>
            <div className={styles.head}>
                <span>{name}</span>
                {field && <Chip>{field}</Chip>}
            </div>
            <p>
                {before !== undefined && (
                    <>
                        <span className={hidden.hidden}>from </span><s>{before}</s>{' '}
                        <span className={hidden.hidden}>to </span>
                    </>
                )}
                {after}
            </p>
            {effect && <p className={styles.effect}>{effect}</p>}
        </div>
    );
}
