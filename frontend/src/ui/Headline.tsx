import type { ReactNode } from 'react';
import { Cross } from './Cross';
import styles from './Headline.module.css';
import { useSettled } from './motion';

export interface HeadlineProps {
    title: string;
    /** The main fact of the page. */
    children: ReactNode;
    note?: string;
    tone?: 'good' | 'bad';
    /**
     * Fact and note tell what is under the pointer or the focus: one line each,
     * so that nothing below moves, and not announced, having been said already.
     */
    reading?: boolean;
}

export function Headline({ title, children, note, tone, reading }: HeadlineProps) {
    const settled = useSettled();
    return (
        <div className={`${styles.headline} ${reading ? styles.reading : ''}`}
            data-settled={settled || undefined}>
            <h1 tabIndex={-1}>{title}</h1>
            <div className={styles.fact} data-testid="fact">{children}</div>
            <div className={`${styles.note} ${tone ? styles[tone] : ''}`}
                role={reading ? undefined : 'status'}>
                {tone === 'bad' && <Cross />}
                <span title={reading ? note : undefined}>{note}</span>
            </div>
        </div>
    );
}
