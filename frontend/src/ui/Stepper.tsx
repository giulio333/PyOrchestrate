import { Button } from './Button';
import { Digits } from './Digits';
import hidden from './hidden.module.css';
import styles from './Stepper.module.css';

export interface StepperProps {
    value: number;
    onChange: (value: number) => void;
    min?: number;
    max?: number;
    unit?: string;
    label: string;
}

export function Stepper({ value, onChange, min = 0, max = Infinity, unit, label }: StepperProps) {
    return (
        <div className={styles.stepper} role="group" aria-label={label}>
            <Button label="One less" blocked={value <= min} onClick={() => onChange(value - 1)}>
                −
            </Button>
            {/* Seen here, and said once by the live region below. */}
            <div className={styles.value} aria-hidden="true">
                <div className={styles.figure}><Digits value={value} /></div>
                <div className={styles.unit}>{unit}</div>
            </div>
            <Button label="One more" blocked={value >= max} onClick={() => onChange(value + 1)}>
                +
            </Button>
            <div className={hidden.hidden} role="status">{value} {unit}</div>
        </div>
    );
}
