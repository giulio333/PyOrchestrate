// What the pages share of the runs: the range shown and the runs themselves.
import { useEffect, useMemo } from 'react';
import { useLocation, useSearchParams } from 'react-router';
import type { EngineState } from '../api/state';
import { buildRuns, type Run } from '../timeline/runs';
import { nameIn } from './search';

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

// The range of the last page with a timeline, for those that have none.
let remembered = RANGES[0]!;

/** The address with the range shown last, which the default needs not say. */
export function useKeptRange() {
    const shown = useRange().range;
    const [params] = useSearchParams();
    const { pathname } = useLocation();
    // Where there is a timeline, an address without a range means the default.
    const timeline = pathname === '/' || nameIn(pathname, 'workloads') !== null;
    const range = timeline || params.has('range') ? shown : remembered;
    useEffect(() => { remembered = range; }, [range]);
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
