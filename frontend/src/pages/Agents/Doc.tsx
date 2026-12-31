import hidden from '../../ui/hidden.module.css';
import { Summary } from '../../ui/Summary';
import styles from './Agents.module.css';
import { firstParagraph, type Line, outline, spans } from './words';

const marked = (line: string) => spans(line).map((part, index) =>
    typeof part === 'string' ? part : <code key={index}>{part.code}</code>);

/** A line that wraps stays under where it starts. */
function Lines({ lines }: { lines: Line[] }) {
    return lines.map(({ text, under }, index) => (
        <div key={index}>
            <div className={styles.textLine}>{marked(text)}</div>
            {under.length > 0 && <div className={styles.indented}><Lines lines={under} /></div>}
        </div>
    ));
}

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
                    <span className={hidden.hidden}>Docstring: </span>{marked(first)}
                </p>
            )}
            {rest && (
                <details className={styles.more}>
                    <Summary name={`More about ${of}`}>More</Summary>
                    <div className={styles.rest}><Lines lines={outline(rest)} /></div>
                </details>
            )}
        </div>
    );
}
