// The right column of the History page: the name and the type to show.
import { useRef, useState, useSyncExternalStore } from 'react';
import { Chevron } from '../ui/Chevron';
import { Field } from '../ui/Field';
import { useDraft, type useFilters } from './filters';
import styles from './History.module.css';
import pages from './Overview.module.css';

// Where History.module.css has one column.
const NARROW = '(max-width: 899.98px)';

function watch(changed: () => void) {
    const query = matchMedia(NARROW);
    query.addEventListener('change', changed);
    return () => query.removeEventListener('change', changed);
}

const useNarrow = () => useSyncExternalStore(watch, () => matchMedia(NARROW).matches);

interface TypesProps {
    /** The types there are, with how many events of each. */
    counts: [string, number][];
    type: string | null;
    onPress: (name: string, count: number, button: Element) => void;
}

function Types({ counts, type, onPress }: TypesProps) {
    return (
        <div className={styles.types} role="group" aria-label="Type">
            {counts.map(([name, count]) => (
                <button key={name} type="button" aria-pressed={name === type}
                    onClick={click => onPress(name, count, click.currentTarget)}>
                    <span>{name}</span>
                    <span>{count}</span>
                </button>
            ))}
        </div>
    );
}

/** The types where they would push the list away: closed, it says the chosen one. */
function FoldedTypes({ onPress, ...types }: TypesProps) {
    // For the words only: the element opens and closes by itself.
    const [open, setOpen] = useState(false);
    const box = useRef<HTMLDetailsElement>(null);
    const press: TypesProps['onPress'] = (...pressed) => {
        // Once chosen it is the list that matters.
        box.current!.querySelector('summary')!.focus();
        box.current!.open = false;
        onPress(...pressed);
    };
    return (
        <details ref={box} className={styles.folded}
            onToggle={toggled => setOpen(toggled.currentTarget.open)}>
            <summary>
                {open || types.type === null ? 'Filter by type' : `Type: ${types.type}`}
                <Chevron />
            </summary>
            <Types {...types} onPress={press} />
        </details>
    );
}

interface HistoryFiltersProps {
    filters: ReturnType<typeof useFilters>;
    counts: [string, number][];
}

export function HistoryFilters({ filters, counts }: HistoryFiltersProps) {
    const { view, agent, type, set } = filters;
    const [draft, setDraft] = useDraft(agent);
    const narrow = useNarrow();
    const write = (value: string) => {
        setDraft(value);
        set({ agent: value }, true);
    };
    const field = useRef<HTMLInputElement>(null);
    const press = (name: string, count: number, button: Element) => {
        const on = name === type;
        // Without events its button goes, and the focus would fall with it. On a narrow
        // page the fold has it, and goes too when that was the only type.
        if (on && !count && (!narrow || counts.length === 1)) {
            const next = button.nextElementSibling as HTMLElement | null;
            (next ?? field.current!).focus();
        }
        set({ type: on ? null : name });
    };
    const all = view === 'all';
    return (
        <aside className={`${pages.aside} ${styles.filters}`}>
            <Field label={all ? 'Agent' : 'Workload'} value={draft} onChange={write}
                placeholder="Any" bare inputRef={field} />
            {all && counts.length > 0 && (narrow
                ? <FoldedTypes counts={counts} type={type} onPress={press} /> : (
                    <section>
                        <h2 className={pages.heading}>Type</h2>
                        <Types counts={counts} type={type} onPress={press} />
                    </section>
                ))}
        </aside>
    );
}
