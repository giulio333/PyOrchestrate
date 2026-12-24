import { useState } from 'react';
import styles from './Timeline.module.css';

/** Words about a count, which open and close; at 0 they keep the last ones. */
export function Note({ count, words, className }: {
    count: number; words: (count: number) => string; className: string;
}) {
    const [last, setLast] = useState(count);
    if (count > 0 && count !== last) setLast(count);
    if (!count && !last) return null;
    return (
        <span className={`${className} ${count ? '' : styles.closed}`} inert={!count}>
            {words(count || last)}
        </span>
    );
}
