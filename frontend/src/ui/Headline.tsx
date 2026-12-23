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
}

export function Headline({ title, children, note, tone }: HeadlineProps) {
    const settled = useSettled();
    return (
        <div className={styles.headline} data-settled={settled || undefined}>
            <h1>{title}</h1>
            <div className={styles.fact}>{children}</div>
            <div className={`${styles.note} ${tone ? styles[tone] : ''}`} role="status">
                {tone === 'bad' && <Cross />}
                <span>{note}</span>
            </div>
        </div>
    );
}
