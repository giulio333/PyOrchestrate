import { Digits } from './Digits';
import { useSettled } from './motion';
import styles from './Slots.module.css';

export function Slots({ used, total }: { used: number; total: number }) {
    const settled = useSettled();
    return (
        <div data-settled={settled || undefined} className={styles.slots}>
            {total <= 32 && (
                <div className={styles.marks} aria-hidden="true">
                    {Array.from({ length: total }, (_, i) => (
                        <span key={i} className={i < used ? styles.used : undefined} />
                    ))}
                </div>
            )}
            <div><Digits value={used} /> of {total} in use</div>
        </div>
    );
}
