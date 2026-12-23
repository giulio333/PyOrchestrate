import { Button } from './Button';
import { Digits } from './Digits';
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
            <Button label="One less" disabled={value <= min} onClick={() => onChange(value - 1)}>
                −
            </Button>
            <div className={styles.value}>
                <div className={styles.figure}><Digits value={value} /></div>
                <div className={styles.unit}>{unit}</div>
            </div>
            <Button label="One more" disabled={value >= max} onClick={() => onChange(value + 1)}>
                +
            </Button>
        </div>
    );
}
