import hidden from '../../ui/hidden.module.css';
import styles from './Agents.module.css';
import { firstParagraph } from './words';

/**
 * A docstring: its first paragraph, and the rest once opened. The line beside it tells it
 * from the words of PyOrchestrate.
 */
export function Doc({ doc, of, otherwise, told = false }: {
    doc: string | null;
    /** What it is about, for whoever hears `More` without seeing where it is. */
    of: string;
    /** What to say without one. */
    otherwise?: string;
    /** The first paragraph is already on the page. */
    told?: boolean;
}) {
    const [first, rest] = firstParagraph(doc);
    if (!first) return otherwise && <p className={styles.does}>{otherwise}</p>;
    if (told && !rest) return null;
    return (
        <div className={told ? undefined : styles.doc}>
            {!told && (
                <p className={styles.does}>
                    <span className={hidden.hidden}>Docstring: </span>{first}
                </p>
            )}
            {rest && (
                <details className={styles.more}>
                    <summary aria-label={`More about ${of}`}>More</summary>
                    <p>{rest}</p>
                </details>
            )}
        </div>
    );
}
