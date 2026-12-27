import type { ReactNode } from 'react';
import { Cross } from './Cross';
import styles from './Headline.module.css';
import { MORPH, useSettled } from './motion';

export interface HeadlineProps {
    title: string;
    /** The main fact of the page. */
    children: ReactNode;
    note?: ReactNode;
    /** Between the fact and the note, such as how far it got. */
    bar?: ReactNode;
    /** The title is the thing that moves from one page to the other. */
    morph?: boolean;
    tone?: 'good' | 'bad';
    /** The note changes by itself, and is not announced. */
    quiet?: boolean;
    /** On a small window the title and the note are on one line, without the fact. */
    compact?: boolean;
    /**
     * What is under the pointer or the focus, told in place of the fact and the
     * note: one line each, in the room of those, so that nothing below moves.
     * Not announced, having been said already.
     */
    reading?: { fact: string; note: string; tone?: 'good' | 'bad' } | null;
}

function noteClass(tone: HeadlineProps['tone'], more = '') {
    return `${styles.note} ${tone ? styles[tone] : ''} ${more}`;
}

export function Headline(
    { title, children, note, bar, tone, reading, morph, quiet, compact }: HeadlineProps,
) {
    const settled = useSettled();
    const shown = reading ?? { note, tone };
    return (
        <div className={`${styles.headline} ${compact ? styles.compact : ''}`}
            data-settled={settled || undefined}>
            <h1 tabIndex={-1} style={morph ? { viewTransitionName: MORPH } : undefined}>{title}</h1>
            {/* The page's own stays, unseen: it gives the room and does not move. */}
            <div className={styles.fact}>
                <div className={reading ? styles.unseen : undefined}
                    data-testid={reading ? undefined : 'fact'}>
                    {children}
                </div>
                {reading && (
                    <div className={styles.over} title={reading.fact} data-testid="fact">
                        {reading.fact}
                    </div>
                )}
            </div>
            {/* It is of the page's own fact, not of what is being read. */}
            {bar && <div className={reading ? styles.unseen : undefined}>{bar}</div>}
            <div className={styles.notes}>
                {reading && (
                    <div className={noteClass(tone, styles.unseen)} aria-hidden="true">
                        {tone === 'bad' && <Cross />}
                        <span>{note}</span>
                    </div>
                )}
                <div className={noteClass(shown.tone, reading ? styles.over : '')}
                    role={reading || quiet ? undefined : 'status'} data-testid="note">
                    {shown.tone === 'bad' && <Cross />}
                    <span title={reading?.note}>{shown.note}</span>
                </div>
            </div>
        </div>
    );
}
