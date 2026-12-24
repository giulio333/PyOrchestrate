// What to correct in a class, the worst first.
import type { Check } from '../../api/types';
import { Chip } from '../../ui/Chip';
import { Cross } from '../../ui/Cross';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { place } from './words';

const LEVELS = { mistake: 'Mistake', warning: 'Warning', tip: 'Tip' };

function Sign({ level }: { level: Check['level'] }) {
    if (level === 'mistake') return <Cross />;
    return <span className={level === 'warning' ? styles.full : styles.empty} aria-hidden="true" />;
}

export function Checks({ checks }: { checks: Check[] }) {
    return (
        <section aria-labelledby="checks">
            <h2 id="checks" className={pages.heading}>Checks</h2>
            {checks.length > 0 && (
                <ul className={styles.stack}>
                    {checks.map(check => (
                        <li key={`${check.code} ${check.title}`} className={styles.check}>
                            <span className={styles.sign}><Sign level={check.level} /></span>
                            <div>
                                <div className={styles.line}>
                                    <Chip>{LEVELS[check.level]}</Chip>
                                    <span className={styles.place}>{place(check)}</span>
                                </div>
                                <b>{check.title}</b>
                                <p className={styles.does}>{check.text}</p>
                            </div>
                        </li>
                    ))}
                </ul>
            )}
            {!checks.some(check => check.level === 'mistake') && (
                <p className={styles.small}>No mistakes found in how the template is used.</p>
            )}
        </section>
    );
}
