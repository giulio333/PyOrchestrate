// The search of the header: a combobox over the names of workloads and agents.
import { type KeyboardEvent, useId, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import type { Agent, Workload } from '../api/types';
import { useReducedMotion } from '../ui/motion';
import { focusHeading } from './focus';
import { type Found, search } from './search';
import styles from './SearchBox.module.css';

const keyOf = ({ label, href }: Found) => JSON.stringify([label, href]);

/** As it is when the address is malformed, such as one ending in `100%`. */
function decoded(path: string): string {
    try {
        return decodeURIComponent(path);
    } catch {
        return path;
    }
}

/** Go to a page found, also when it is the one already open. */
function useGoTo() {
    const navigate = useNavigate();
    const { pathname } = useLocation();
    const reduced = useReducedMotion();
    return (href: string) => {
        // The path does not change, so nothing else would take the focus of the option.
        if (decoded(pathname) === decoded(href)) focusHeading();
        void navigate(href, { viewTransition: !reduced });
    };
}

/** What is typed, whether the list is open and which option is marked. */
function useSearch(workloads: Workload[], agents: Agent[]) {
    const [query, setQuery] = useState('');
    const [open, setOpen] = useState(false);
    // By what it is: a reading may add or take away options around it.
    const [marked, setMarked] = useState<string | null>(null);
    const goTo = useGoTo();
    const found = search(query, workloads, agents);
    const shown = open && query.trim() !== '';
    const active = shown ? found.findIndex(item => keyOf(item) === marked) : -1;
    const close = () => { setOpen(false); setMarked(null); };
    const type = (text: string) => { setQuery(text); setOpen(true); setMarked(null); };
    const choose = (item: Found) => { setQuery(''); close(); goTo(item.href); };
    const move = (step: number) => {
        setOpen(true);
        if (!found.length) return;
        const next = active < 0 && step < 0 ? found.length - 1 : active + step;
        setMarked(keyOf(found[(next + found.length) % found.length]!));
    };
    const keys = (event: KeyboardEvent) => {
        const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
        if (step !== undefined) {
            event.preventDefault();
            move(step);
        } else if (event.key === 'Enter' && shown && found.length) {
            choose(found[Math.max(0, active)]!);
        } else if (event.key === 'Escape') {
            close();
        }
    };
    return { query, found, shown, active, type, choose, close, keys };
}

export function SearchBox({ workloads, agents }: { workloads: Workload[]; agents: Agent[] }) {
    const { query, found, shown, active, type, choose, close, keys } =
        useSearch(workloads, agents);
    const id = useId();
    return (
        // A press on an option moves the focus to it: only leaving both closes. The
        // heading that takes it next then shows no ring, as it would after the input.
        <div className={styles.search} onBlur={event => {
            if (!event.currentTarget.contains(event.relatedTarget)) close();
        }} onKeyDown={event => {
            // A press released elsewhere leaves the focus on the option: the keys
            // work from there too, and give it back to the field.
            if (['ArrowDown', 'ArrowUp', 'Escape', 'Enter'].includes(event.key)) {
                const options = [...event.currentTarget.querySelectorAll('[role="option"]')];
                const on = found[options.indexOf(event.target as Element)];
                event.currentTarget.querySelector('input')!.focus();
                if (on && event.key === 'Enter') return choose(on);
            }
            keys(event);
        }}>
            <input type="text" role="combobox" aria-label="Search" autoComplete="off"
                spellCheck={false} placeholder="Search workloads and agents" value={query}
                aria-autocomplete="list" aria-expanded={shown && found.length > 0}
                aria-controls={`${id}list`}
                aria-activedescendant={active < 0 ? undefined : `${id}${active}`}
                onChange={event => type(event.target.value)} />
            <div className={styles.popup}>
                <ul id={`${id}list`} role="listbox" aria-label="Found">
                    {shown && found.map((item, i) => (
                        <li key={keyOf(item)} id={`${id}${i}`} role="option"
                            aria-selected={i === active} title={item.label}
                            tabIndex={-1} onClick={() => choose(item)}>
                            {item.label}
                        </li>
                    ))}
                </ul>
                <div role="status">
                    {shown && !found.length && (
                        <p>Nothing matches &quot;{query.trim()}&quot;</p>
                    )}
                </div>
            </div>
        </div>
    );
}
