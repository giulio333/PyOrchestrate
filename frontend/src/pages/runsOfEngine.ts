// What the pages share of the runs: the range shown and the runs themselves.
import { useMemo } from 'react';
import { useSearchParams } from 'react-router';
import type { EngineState } from '../api/state';
import { buildRuns, type Run } from '../timeline/runs';

export const RANGES = [
    { value: '15m', label: '15 min', seconds: 900 },
    { value: '1h', label: '1 h', seconds: 3600 },
    { value: '6h', label: '6 h', seconds: 21_600 },
    { value: '24h', label: '24 h', seconds: 86_400 },
];

/** The range the address asks for; choosing one does not add to the history. */
export function useRange() {
    const [params, setParams] = useSearchParams();
    const range = RANGES.find(item => item.value === params.get('range')) ?? RANGES[0]!;
    const choose = (value: string) => setParams(old => {
        old.set('range', value);
        return old;
    }, { replace: true });
    return { range, choose };
}

/** The address with the range shown now, which the default needs not say. */
export function useKeptRange() {
    const { range } = useRange();
    return (path: string) =>
        (range === RANGES[0] ? path : `${path}?range=${range.value}`);
}

/** The runs, built again only when an event or an agent that matters is new. */
export function useRuns({ events, agents }: EngineState): Run[] {
    const alive = agents.filter(agent => agent.alive && agent.workload !== null);
    const matters = JSON.stringify(
        alive.map(agent => [agent.agent_name, agent.workload, agent.revision]));
    return useMemo(() => buildRuns(events, alive), [events, matters]);
}
