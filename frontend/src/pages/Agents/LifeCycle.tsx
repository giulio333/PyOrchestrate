// The methods an agent goes through, in the order they run.
import type { DescribedClass, LifeCycleStep } from '../../api/types';
import { Chip } from '../../ui/Chip';
import { Cross } from '../../ui/Cross';
import hidden from '../../ui/hidden.module.css';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { Doc } from './Doc';
import { listed, loopReplaced, place, said } from './words';

/** The sign of a step; the chips beside it say the same. */
function Dot({ status, running }: { status: LifeCycleStep['status']; running: boolean }) {
    if (status === 'forbidden') {
        return <span className={styles.dot} aria-hidden="true"><Cross /></span>;
    }
    const kind = status === 'template' ? styles.empty : styles.full;
    return (
        <span className={`${styles.dot} ${kind} ${running ? styles.running : ''}`}
            aria-hidden="true" />
    );
}

function Step({ step, entry, on }: { step: LifeCycleStep; entry: DescribedClass; on: boolean }) {
    const { name, status, required, method } = step;
    const { template, runs_in } = entry;
    const repeats = step.repeats && !loopReplaced(entry);
    const running = repeats && on;
    const { doc, besides } = said(step, runs_in);
    return (
        <li className={running ? styles.loop : undefined}>
            <Dot status={status} running={running} />
            <div className={styles.line}>
                <b>{name}()</b>
                {status === 'forbidden' && <Chip>Must not be overridden</Chip>}
                {required && <Chip>Required</Chip>}
                {repeats && template === 'Periodic' && <Chip>Every execution_interval</Chip>}
                {status === 'template' && <Chip>From {template}</Chip>}
                {method?.defined_in && <Chip>In {method.defined_in}</Chip>}
                {running && <span className={hidden.hidden}>Running now</span>}
                {method && <span className={styles.where}>{place(method)}</span>}
            </div>
            <Doc doc={doc} of={`${name}()`} />
            {besides && <p className={styles.does}>{besides}</p>}
        </li>
    );
}

export function LifeCycle({ entry, on }: {
    entry: DescribedClass;
    /** An agent of this class is running. */
    on: boolean;
}) {
    const { template, life_cycle, managed } = entry;
    return (
        <section className={styles.first} aria-labelledby="life-cycle">
            <h2 id="life-cycle" className={pages.heading}>Life cycle</h2>
            <p className={styles.small}>
                A full dot is a method written in this class, an empty one comes from the
                template.
            </p>
            <ol className={styles.life}>
                {life_cycle.map(step => (
                    <Step key={step.name} step={step} entry={entry} on={on} />
                ))}
            </ol>
            <p className={styles.small}>
                {template} runs {listed(managed.map(name => `${name}()`))} itself. They are not
                to be overridden.
                {template === 'Pool' && ' The agents inside the pool are not shown.'}
            </p>
        </section>
    );
}
