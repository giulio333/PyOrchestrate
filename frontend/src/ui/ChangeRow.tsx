import styles from './ChangeRow.module.css';
import { Chip } from './Chip';
import { Cross } from './Cross';
import hidden from './hidden.module.css';

export interface ChangedField {
    field?: string;
    before?: string;
    after: string;
}

export interface ChangeRowProps extends Partial<ChangedField> {
    name: string;
    /** Pressed, the name leads to the thing. */
    onName?: () => void;
    /** When several fields change, each has a line of its own. */
    fields?: ChangedField[];
    /** The whole thing goes: a cross stands before the words. */
    removed?: boolean;
    /** What the change does to what is running, from the preview. */
    effect?: string;
}

function Values({ before, after }: ChangedField) {
    return (
        <>
            {before !== undefined && (
                <>
                    <span className={hidden.hidden}>from </span><s>{before}</s>{' '}
                    <span className={hidden.hidden}>to </span>
                </>
            )}
            <span>{after}</span>
        </>
    );
}

export function ChangeRow(
    { name, onName, field, before, after, fields, removed, effect }: ChangeRowProps,
) {
    return (
        <div className={styles.change}>
            <div className={styles.head}>
                {onName
                    ? <button type="button" onClick={onName}>{name}</button>
                    : <span>{name}</span>}
                {field && <Chip>{field}</Chip>}
            </div>
            {after !== undefined && (
                <p className={styles.values}>
                    {removed && <Cross />}<Values before={before} after={after} />
                </p>
            )}
            {fields?.map(item => (
                <p key={item.field} className={styles.values}>
                    <Chip>{item.field}</Chip><Values {...item} />
                </p>
            ))}
            {effect && <p className={styles.effect}>{effect}</p>}
        </div>
    );
}
