import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { Chip } from './Chip';
import { useSettled } from './motion';
import styles from './WorkloadRow.module.css';

export interface WorkloadRowProps {
    name: string;
    /** A ReplicaRing or a JobMark. */
    mark: ReactNode;
    chip?: string;
    detail?: string;
    state: string;
    tone?: 'good' | 'bad' | 'moving' | 'plain';
    href?: string;
}

export function WorkloadRow(props: WorkloadRowProps) {
    const { name, mark, chip, detail, state, tone = 'plain', href } = props;
    const settled = useSettled();
    const content = (
        <>
            {mark}
            <span className={styles.text}>
                <span className={styles.name}>{name}</span>
                <span className={styles.detail}>
                    {chip && <Chip>{chip}</Chip>}
                    {detail && <span className={styles.words} title={detail}>{detail}</span>}
                </span>
            </span>
            <span className={`${styles.state} ${styles[tone]}`}>{state}</span>
        </>
    );
    const shared = { className: styles.row, 'data-settled': settled || undefined };
    return href
        ? <Link to={href} {...shared}>{content}</Link>
        : <div {...shared}>{content}</div>;
}
