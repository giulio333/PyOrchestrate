// The name over the lines of a workload that has a page.
import type { MouseEvent } from 'react';
import { Link } from 'react-router';
import { MORPH, useReducedMotion } from '../ui/motion';
import { useMorph } from './morph';
import { useKeptRange } from './runsOfEngine';
import { workloadHref } from './search';

interface TimelineNameProps {
    name: string;
    className: string;
    alone: boolean;
    /** This name, not the row of the workload, is what was pressed. */
    pressed: boolean;
    onPress: (name: string) => void;
}

/** A press that leads elsewhere, not one that opens another tab. */
const leaves = (event: MouseEvent) => event.button === 0
    && !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);

export function TimelineName({ name, className, alone, pressed, onPress }: TimelineNameProps) {
    const reduced = useReducedMotion();
    const href = useKeptRange()(workloadHref(name));
    const morph = useMorph(href, alone) && pressed;
    return (
        <Link to={href} viewTransition={!reduced} className={className}
            style={morph ? { viewTransitionName: MORPH } : undefined}
            onClick={event => { if (leaves(event)) onPress(name); }}>{name}</Link>
    );
}
