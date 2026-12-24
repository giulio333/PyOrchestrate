import hidden from '../../ui/hidden.module.css';
import styles from './Agents.module.css';
import { firstParagraph } from './words';

/**
 * A docstring: its first paragraph, and the rest once opened. It is between quotes, as
 * in the code, because beside it there may be words of PyOrchestrate.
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
    const quote = (at: string) => (told ? '' : `${styles.doc} ${at}`);
    return (
        <>
            {!told && first && (
                <p className={`${styles.does} ${quote(styles.opens!)} ${rest ? '' : styles.closes}`}>
                    <span className={hidden.hidden}>Docstring: </span>{first}
                </p>
            )}
            {!first && otherwise && <p className={styles.does}>{otherwise}</p>}
            {rest && (
                <details className={styles.more}>
                    <summary aria-label={`More about ${of}`}>More</summary>
                    <p className={quote(styles.closes!)}>{rest}</p>
                </details>
            )}
        </>
    );
}
