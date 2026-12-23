import type { ReactNode } from 'react';
import { Cross } from './Cross';
import styles from './Notice.module.css';

export interface NoticeProps {
    title?: string;
    tone?: 'plain' | 'bad';
    children?: ReactNode;
}

export function Notice({ title, tone, children }: NoticeProps) {
    return (
        <div className={styles.notice} role={tone === 'bad' ? 'alert' : 'status'}>
            {tone === 'bad' && <Cross />}
            <div>
                {title && <strong>{title}</strong>}
                {children}
            </div>
        </div>
    );
}
