// The methods an agent goes through, in the order they run.
import type { DescribedClass, LifeCycleStep } from '../../api/types';
import { Chip } from '../../ui/Chip';
import { Cross } from '../../ui/Cross';
import hidden from '../../ui/hidden.module.css';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { Doc } from './Doc';
import { listed, place } from './words';

/** The sign of a step; the chips beside it say the same. */
function Dot({ status, running }: { status: LifeCycleStep['status']; running: boolean }) {
    if (status === 'forbidden') {
        return <span className={styles.dot} aria-hidden="true"><Cross /></span>;
    }
    const kind = running ? styles.running : status === 'template' ? styles.empty : styles.full;
    return <span className={`${styles.dot} ${kind}`} aria-hidden="true" />;
}

function Step({ step, template, on }: {
    step: LifeCycleStep; template: string; on: boolean;
}) {
    const { name, summary, status, required, repeats, method } = step;
    const running = repeats && on;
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
            <Doc doc={status === 'template' ? summary : method?.doc ?? null} of={`${name}()`}
                otherwise={status === 'forbidden' ? summary
                    : 'No docstring yet: what you write there appears here.'} />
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
                    <Step key={step.name} step={step} template={template} on={on} />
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
