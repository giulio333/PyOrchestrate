import type { ReactNode } from 'react';
import { Cross } from './Cross';
import styles from './Notice.module.css';

export interface NoticeProps {
    title?: string;
    tone?: 'plain' | 'bad';
    /** It interrupts a screen reader, as what is `bad` always does. */
    urgent?: boolean;
    children?: ReactNode;
}

export function Notice({ title, tone, urgent, children }: NoticeProps) {
    return (
        <div className={styles.notice} role={urgent || tone === 'bad' ? 'alert' : 'status'}>
            {tone === 'bad' && <Cross />}
            <div>
                {title && <strong>{title}</strong>}
                {children}
            </div>
        </div>
    );
}
