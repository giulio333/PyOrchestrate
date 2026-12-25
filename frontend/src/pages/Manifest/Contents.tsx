// The index of the form, beside it: every section, the names in the one that is read,
// and what the draft does to them. On a narrow page one line takes its place.
import { type CSSProperties, type RefObject, useLayoutEffect, useRef } from 'react';
import { Chevron } from '../../ui/Chevron';
import { Cross } from '../../ui/Cross';
import hidden from '../../ui/hidden.module.css';
import pages from '../Overview.module.css';
import type { Entry, Part } from './entries';
import styles from './Contents.module.css';
import { useCurrent, type Whereabouts } from './whereabouts';

interface IndexProps {
    parts: Part[];
    whereabouts: Whereabouts;
}

const holds = ({ key, entries }: Part, place: string | undefined) =>
    key === place || entries.some(entry => entry.key === place);

/** Of a section: the worst there is in it, or else how many things. */
function wordsOf({ refused, edited, count }: Part): string {
    if (refused) return 'Refused';
    return edited ? `${edited} edited` : String(count || '');
}

function Said({ children }: { children: string | undefined }) {
    if (!children) return null;
    const isRefused = children === 'Refused';
    return (
        <span className={styles.said}>
            {isRefused && <Cross />}
            <span className={isRefused ? hidden.hidden : undefined}>{children}</span>
        </span>
    );
}

function bringInSight(box: HTMLElement) {
    const item = box.querySelector('[aria-current]');
    if (!item) return;
    const [seen, own] = [box.getBoundingClientRect(), item.getBoundingClientRect()];
    const isSeen = own.top >= seen.top + own.height && own.bottom <= seen.bottom - own.height;
    // Not scrollIntoView, which would move the page as well.
    if (!isSeen) box.scrollTop += (own.top + own.bottom - seen.top - seen.bottom) / 2;
}

/** The current name stays in sight, and an edge fades when there are more beyond it. */
function useInSight(list: RefObject<HTMLElement | null>, current: string | undefined) {
    useLayoutEffect(() => { bringInSight(list.current!); }, [list, current]);
    useLayoutEffect(() => {
        const box = list.current!;
        const fade = () => {
            const { scrollTop, scrollHeight, clientHeight } = box;
            box.toggleAttribute('data-above', scrollTop > 1);
            box.toggleAttribute('data-below', scrollTop + clientHeight < scrollHeight - 1);
        };
        // The list gives way to what comes above it.
        const resized = new ResizeObserver(() => { bringInSight(box); fade(); });
        resized.observe(box);
        box.addEventListener('scroll', fade, { passive: true });
        return () => {
            resized.disconnect();
            box.removeEventListener('scroll', fade);
        };
    }, [list]);
}

function Names({ entries, current, onGo }: {
    entries: Entry[]; current: string | undefined; onGo: (key: string) => void;
}) {
    const list = useRef<HTMLUListElement>(null);
    useInSight(list, current);
    return (
        <ul ref={list} className={styles.names}>
            {entries.map(({ key, name, sign }) => (
                <li key={key}>
                    <button type="button" onClick={() => onGo(key)}
                        aria-current={key === current ? 'location' : undefined}>
                        <span title={name}>{name}</span> <Said>{sign}</Said>
                    </button>
                </li>
            ))}
        </ul>
    );
}

export function Index({ parts, whereabouts }: IndexProps) {
    const current = useCurrent(whereabouts);
    const read = parts.find(part => holds(part, current));
    return (
        <nav className={`${styles.index} ${read?.entries.length ? styles.named : ''}`}
            aria-label="On this page" style={{ '--parts': parts.length } as CSSProperties}>
            <h2 className={pages.heading}>On this page</h2>
            <ul className={styles.parts}>
                {parts.map(part => (
                    <li key={part.key} className={part === read ? styles.read : undefined}>
                        <button type="button" onClick={() => whereabouts.go(part.key)}
                            aria-current={part.key === current ? 'location' : undefined}>
                            <span>{part.title}</span> <Said>{wordsOf(part)}</Said>
                        </button>
                        {part === read && part.entries.length > 0 && (
                            <Names entries={part.entries} current={current} onGo={whereabouts.go} />
                        )}
                    </li>
                ))}
            </ul>
        </nav>
    );
}

const optionOf = ({ name, sign }: Entry) => (sign ? `${name} (${sign.toLowerCase()})` : name);

/** Where one is, over the form; pressed, the menu of the browser with all of the index. */
export function GoTo({ parts, whereabouts }: IndexProps) {
    const current = useCurrent(whereabouts);
    const read = parts.find(part => holds(part, current)) ?? parts[0]!;
    const entry = read.entries.find(({ key }) => key === current);
    return (
        <div className={styles.line}>
            {/* The menu says the same. */}
            <span className={entry && styles.of} aria-hidden="true">{read.title}</span>
            {entry && <span className={styles.name} aria-hidden="true">{entry.name}</span>}
            <span className={styles.opens}><Chevron /></span>
            <select aria-label="Go to" value={entry?.key ?? read.key}
                onChange={event => whereabouts.go(event.target.value)}>
                {parts.map(part => (
                    <optgroup key={part.key} label={part.title}>
                        <option value={part.key}>{part.title}</option>
                        {part.entries.map(item => (
                            <option key={item.key} value={item.key}>{optionOf(item)}</option>
                        ))}
                    </optgroup>
                ))}
            </select>
        </div>
    );
}
