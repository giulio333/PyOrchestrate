// What to show of the lines, and the button that holds them still.
import { useEffect, useRef } from 'react';
import type { LogFilters } from '../../api/logs';
import type { EngineState } from '../../api/state';
import { Button } from '../../ui/Button';
import { Choice } from '../../ui/Choice';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { useDraft } from '../filters';
import { useHeadingAfter } from '../focus';
import styles from './Logs.module.css';
import { counted, levelNames } from './words';

/** The address follows what is typed after this: each text is asked of the orchestrator. */
const TYPING_MS = 300;

const named = (names: string[], all: string) => [
    { value: '', label: all }, ...names.sort().map(name => ({ value: name, label: name })),
];

/** Shown once a workload or an agent is chosen, so also for whoever comes from a replica. */
function AgentChoice({ filters, data, onChange }: {
    filters: LogFilters; data: EngineState; onChange: (agent: string) => void;
}) {
    const running = data.agents.filter(({ alive, workload }) =>
        alive && (!filters.workload || workload === filters.workload));
    // It goes when it is set to all of them, with the focus in it.
    const box = useRef<HTMLDivElement>(null);
    useHeadingAfter(box);
    return (
        <div ref={box}>
            <Select label="Agent" unlabelled value={filters.agent} onChange={onChange}
                options={named(running.map(item => item.agent_name), 'All agents')} />
        </div>
    );
}

export interface BarProps {
    filters: LogFilters;
    onFilter: (values: Partial<LogFilters>, replace?: boolean) => void;
    data: EngineState;
    paused: boolean;
    /** Lines that came while it was paused. */
    fresh: number;
    onToggle: () => void;
}

export function Bar({ filters, onFilter, data, paused, fresh, onToggle }: BarProps) {
    const { workload, agent, level } = filters;
    const [text, setText] = useDraft(filters.text);
    const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
    // Later the address may be that of another page.
    useEffect(() => () => clearTimeout(timer.current), []);
    const write = (value: string) => {
        setText(value);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => onFilter({ text: value }, true), TYPING_MS);
    };
    // With what has just been typed, or the address would take it back.
    const choose = (values: Partial<LogFilters>) => {
        clearTimeout(timer.current);
        onFilter({ text, ...values });
    };
    const leave = () => {
        clearTimeout(timer.current);
        onFilter({ text }, true);
    };
    const names = data.workloads.map(item => item.name);
    return (
        <div className={styles.bar}>
            <div className={styles.levels}>
                <Choice label="Level" options={levelNames} value={level}
                    onChange={value => choose({ level: value as LogFilters['level'] })} />
            </div>
            <Select label="Workload" unlabelled value={workload}
                options={named(names, 'All workloads')}
                onChange={value => choose({ workload: value })} />
            {(workload || agent) && (
                <AgentChoice filters={filters} data={data}
                    onChange={value => choose({ agent: value })} />
            )}
            <Field label="Text" unlabelled value={text} onChange={write} onLeave={leave}
                placeholder="Search messages" />
            <Button onClick={onToggle}>
                {!paused ? 'Pause' : fresh ? counted(fresh, 'new line') : 'Resume'}
            </Button>
        </div>
    );
}
