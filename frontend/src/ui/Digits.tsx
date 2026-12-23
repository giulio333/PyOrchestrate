import type { CSSProperties } from 'react';
import styles from './Digits.module.css';
import hidden from './hidden.module.css';
import { useSettled } from './motion';

const FIGURES = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];

/** A number whose figures roll to a new value; a screen reader hears the value. */
export function Digits({ value }: { value: number | string }) {
    const settled = useSettled();
    const text = String(value);
    return (
        <span className={styles.digits} data-settled={settled || undefined}>
            <span className={hidden.hidden}>{text}</span>
            {[...text].map((character, i) => {
                // Counted from the right: the units keep their place when it grows.
                const place = text.length - i;
                if (character < '0' || character > '9') {
                    return <span key={`s${place}`} aria-hidden="true">{character}</span>;
                }
                return (
                    <span key={place} className={styles.figure} aria-hidden="true">
                        <span className={styles.roll}
                            style={{ '--figure': character } as CSSProperties}>
                            {FIGURES.map(figure => <span key={figure}>{figure}</span>)}
                        </span>
                    </span>
                );
            })}
        </span>
    );
}
