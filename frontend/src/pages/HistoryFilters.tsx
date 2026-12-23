// The right column of the History page: the agent and the type to show.
import { useRef } from 'react';
import { Field } from '../ui/Field';
import { useDraft, type useFilters } from './filters';
import styles from './History.module.css';
import pages from './Overview.module.css';

interface HistoryFiltersProps {
    filters: ReturnType<typeof useFilters>;
    /** The types there are, with how many events of each. */
    counts: [string, number][];
}

export function HistoryFilters({ filters: { agent, type, set }, counts }: HistoryFiltersProps) {
    const [draft, setDraft] = useDraft(agent);
    const write = (value: string) => {
        setDraft(value);
        set({ agent: value }, true);
    };
    const field = useRef<HTMLInputElement>(null);
    const press = (name: string, count: number, button: Element) => {
        const on = name === type;
        // Without events its button goes, and the focus would fall with it.
        if (on && !count) {
            const next = button.nextElementSibling as HTMLElement | null;
            (next ?? field.current!).focus();
        }
        set({ type: on ? null : name });
    };
    return (
        <aside className={`${pages.aside} ${styles.filters}`}>
            <Field label="Agent" value={draft} onChange={write} placeholder="Any" bare
                inputRef={field} />
            {counts.length > 0 && (
                <section>
                    <h2 className={pages.heading} id="history-type">Type</h2>
                    <div className={styles.types} role="group" aria-labelledby="history-type">
                        {counts.map(([name, count]) => (
                            <button key={name} type="button" aria-pressed={name === type}
                                onClick={click => press(name, count, click.currentTarget)}>
                                <span>{name}</span>
                                <span>{count}</span>
                            </button>
                        ))}
                    </div>
                </section>
            )}
        </aside>
    );
}
