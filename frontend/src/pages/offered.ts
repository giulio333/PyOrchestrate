// What a workload offers to who calls it: from its classes, and from the connections.
import type { ClassesAnswer, Connections, DescribedCapability } from '../api/types';
import { currentClass } from './Agents/words';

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

/** How one capability of a workload is reached over HTTP, and when it was last called. */
export function useOf(connections: Connections, workload: string, capability: string) {
    const own = new Set(servicesOf(connections, workload));
    const times = connections.calls
        .filter(call => call.workload === workload && call.capability === capability)
        .map(call => call.last);
    return {
        last: times.length ? Math.max(...times) : null,
        addresses: connections.routes
            .filter(route => own.has(route.service) && route.capabilities.includes(capability))
            .map(route => route.address),
    };
}
