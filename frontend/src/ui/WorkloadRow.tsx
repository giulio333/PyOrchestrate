import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { Chevron } from './Chevron';
import { Chip } from './Chip';
import { MORPH, useReducedMotion, useSettled } from './motion';
import styles from './WorkloadRow.module.css';

export interface WorkloadRowProps {
    name: string;
    /** A ReplicaRing or a JobMark; an agent class has none. */
    mark?: ReactNode;
    chip?: string;
    detail?: string;
    state: string;
    tone?: 'good' | 'bad' | 'moving' | 'plain';
    href?: string;
    /** The name is the thing that moves from one page to the other. */
    morph?: boolean;
}

export function WorkloadRow(props: WorkloadRowProps) {
    const { name, mark, chip, detail, state, tone = 'plain', href, morph } = props;
    const reduced = useReducedMotion();
    const settled = useSettled();
    const content = (
        <>
            {mark}
            <span className={styles.text}>
                <span className={styles.name}
                    style={morph ? { viewTransitionName: MORPH } : undefined}>{name}</span>
                <span className={styles.detail}>
                    {chip && <Chip>{chip}</Chip>}
                    {detail && <span className={styles.words} title={detail}>{detail}</span>}
                </span>
            </span>
            <span className={`${styles.state} ${styles[tone]}`}>{state}</span>
            {href && <Chevron />}
        </>
    );
    const shared = { className: styles.row, 'data-settled': settled || undefined };
    return href
        ? <Link to={href} viewTransition={!reduced} {...shared}>{content}</Link>
        : <div {...shared}>{content}</div>;
}
