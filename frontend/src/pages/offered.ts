// What a workload offers to who calls it: from its classes, and from the connections.
import type { ClassesAnswer, Connections, DescribedCapability } from '../api/types';
import { currentClass } from './Agents/words';
import { ago } from './Map/sentences';
import { outcomesOf } from './outcomes';

/** Undefined while the class is not read, or where it cannot be. */
export function offeredBy(
    answer: ClassesAnswer | undefined, workload: string,
): DescribedCapability[] | undefined {
    const entry = currentClass(answer, workload);
    return entry && entry.error === null ? entry.capabilities : undefined;
}

/** The Services that lead to a workload. */
export const servicesOf = ({ services }: Connections, workload: string): string[] =>
    services.filter(item => item.workload === workload).map(item => item.name);

/** How one capability of a workload is reached over HTTP, and how its calls went. */
export function useOf(connections: Connections, workload: string, capability: string) {
    const own = new Set(servicesOf(connections, workload));
    const calls = connections.calls
        .filter(call => call.workload === workload && call.capability === capability);
    return {
        last: calls.length ? Math.max(...calls.map(call => call.last)) : null,
        count: calls.reduce((total, { count }) => total + count, 0),
        ...outcomesOf(calls),
        addresses: connections.routes
            .filter(route => own.has(route.service) && route.capabilities.includes(capability))
            .map(route => route.address),
    };
}

/** `Called 30 s ago · 100 calls · 4 expected errors (last: no_courier) · 1 failed`. */
export function usedIn(
    { last, count, expected, failed }: ReturnType<typeof useOf>, now: number,
): string {
    if (last === null) return 'Never called';
    const errors = expected && `${expected.count} expected ${expected.count === 1 ? 'error' : 'errors'}`;
    return [
        `Called ${ago(last, now).toLowerCase()}`, `${count} ${count === 1 ? 'call' : 'calls'}`,
        expected && `${errors} (last: ${expected.reason})`, failed && `${failed.count} failed`,
    ].filter(Boolean).join(' · ');
}
