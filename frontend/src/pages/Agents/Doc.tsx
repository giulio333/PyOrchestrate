import styles from './Agents.module.css';
import { firstParagraph } from './words';

/** A docstring: its first paragraph, and the rest once opened. */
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
    const lead = told ? '' : first || otherwise;
    return (
        <>
            {lead && <p className={styles.does}>{lead}</p>}
            {rest && (
                <details className={styles.more}>
                    <summary aria-label={`More about ${of}`}>More</summary>
                    <p>{rest}</p>
                </details>
            )}
        </>
    );
}
