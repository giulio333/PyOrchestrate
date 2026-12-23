// The search of the header: a combobox over the names of workloads and agents.
import { type KeyboardEvent, useId, useState } from 'react';
import { useNavigate } from 'react-router';
import type { Agent, Workload } from '../api/types';
import { type Found, search } from './search';
import styles from './SearchBox.module.css';

/** What is typed, whether the list is open and which option is marked. */
function useSearch(workloads: Workload[], agents: Agent[]) {
    const [query, setQuery] = useState('');
    const [open, setOpen] = useState(false);
    const [marked, setMarked] = useState(-1);
    const navigate = useNavigate();
    const found = search(query, workloads, agents);
    const shown = open && query.trim() !== '';
    const active = shown && marked < found.length ? marked : -1;
    const close = () => { setOpen(false); setMarked(-1); };
    const type = (text: string) => { setQuery(text); setOpen(true); setMarked(-1); };
    const choose = (item: Found) => { setQuery(''); close(); void navigate(item.href); };
    const move = (step: number) => {
        setOpen(true);
        if (!found.length) return;
        const next = active < 0 && step < 0 ? found.length - 1 : active + step;
        setMarked((next + found.length) % found.length);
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
        <div className={styles.search}>
            <input type="text" role="combobox" aria-label="Search" autoComplete="off"
                spellCheck={false} placeholder="Search workloads and agents" value={query}
                aria-autocomplete="list" aria-expanded={shown && found.length > 0}
                aria-controls={`${id}list`}
                aria-activedescendant={active < 0 ? undefined : `${id}${active}`}
                onChange={event => type(event.target.value)} onKeyDown={keys} onBlur={close} />
            {/* A press on the list must not take the focus, which would close it. */}
            <div className={styles.popup} onMouseDown={event => event.preventDefault()}>
                <ul id={`${id}list`} role="listbox" aria-label="Found">
                    {shown && found.map((item, i) => (
                        <li key={`${item.href} ${item.label}`} id={`${id}${i}`} role="option"
                            aria-selected={i === active} title={item.label}
                            onClick={() => choose(item)}>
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
