// The methods an agent goes through: those that are written, and those that can be.
import { Fragment } from 'react';
import type { DescribedClass, LifeCycleStep } from '../../api/types';
import { Chip } from '../../ui/Chip';
import { Cross } from '../../ui/Cross';
import hidden from '../../ui/hidden.module.css';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { Doc } from './Doc';
import { explained, lifeGroups, loopReplaced, place, signMeans } from './words';

const SIGNS = { written: styles.written, template: styles.open, forbidden: '' };

/** The sign of a step; the title over it, or the chip beside it, says the same. */
function Sign({ step, running }: { step: LifeCycleStep; running: boolean }) {
    const { status } = step;
    return (
        <span className={`${styles.mark} ${SIGNS[status]} ${running ? styles.running : ''}`}
            aria-hidden="true">
            {status === 'forbidden' && <Cross />}
            {status === 'written' && (
                <svg width="16" height="16" viewBox="0 0 16 16"><path d="M4.8 8.3l2.2 2.2 4.2-4.6" /></svg>
            )}
            <span className={styles.tip}>{signMeans(step)}</span>
        </span>
    );
}

function Step({ step, entry, on }: { step: LifeCycleStep; entry: DescribedClass; on: boolean }) {
    const { name, status, required, method } = step;
    const { template } = entry;
    const repeats = step.repeats && !loopReplaced(entry);
    const running = repeats && on;
    const alone = entry.checks.some(
        check => check.code === 'super-not-called' && check.method === name);
    return (
        <li className={status === 'template' ? styles.left : undefined}>
            <Sign step={step} running={running} />
            <div className={styles.line}>
                <b>{name}()</b>
                {status === 'forbidden' && <Chip>Must not be overridden</Chip>}
                {required && <Chip>Required</Chip>}
                {repeats && template === 'Periodic' && <Chip>Every execution_interval</Chip>}
                {alone && <span className={styles.wrong}><Cross /> super() not called</span>}
                {method?.defined_in && <Chip>In {method.defined_in}</Chip>}
                {/* Not that it is at this instant: nobody tells. */}
                {running && <span className={hidden.hidden}>An agent is running</span>}
                {method && <span className={styles.where}>{place(method)}</span>}
            </div>
            <p className={styles.does}>{explained(step)}</p>
            <Doc doc={method?.doc ?? null} of={`${name}()`} />
        </li>
    );
}

export function LifeCycle({ entry, on }: {
    entry: DescribedClass;
    /** An agent of this class is running. */
    on: boolean;
}) {
    const { template, life_cycle } = entry;
    return (
        <section className={styles.first} aria-labelledby="life-cycle">
            <h2 id="life-cycle" className={pages.heading}>Methods PyOrchestrate calls</h2>
            {lifeGroups(life_cycle).map(({ title, steps }, at) => (
                <Fragment key={title}>
                    <h3 id={`life-cycle-${at}`} className={styles.group}>{title}</h3>
                    <ol className={styles.life} aria-labelledby={`life-cycle-${at}`}>
                        {steps.map(step => (
                            <Step key={step.name} step={step} entry={entry} on={on} />
                        ))}
                    </ol>
                </Fragment>
            ))}
            {template === 'Pool' && (
                <p className={styles.small}>The agents inside the pool are not shown.</p>
            )}
        </section>
    );
}
