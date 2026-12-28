// What a workload waits for before it starts: the ones it depends on.
import type { Workload } from '../api/types';

/** An orchestrator older than the console does not tell. */
const unmet = ({ waiting_for }: Workload) => waiting_for ?? [];

/** The workloads it waits for, in few words, null for none: `db and migrate`. */
export function awaited(workload: Workload): string | null {
    const names = unmet(workload).map(({ name }) => name);
    if (!names.length) return null;
    return names.length > 2 ? `${names.length} workloads` : names.join(' and ');
}

/** Each of them with what it lacks: `db is not ready, migrate has not ended`. */
export const whyWaiting = (workload: Workload): string =>
    unmet(workload).map(({ name, reason }) => `${name} ${reason}`).join(', ');

/** Replicas that have a slot and are not ready yet: these do not wait. */
export const onTheirWay = ({ starting, active, ready }: Workload) =>
    starting + Math.max(0, active - ready);
