// Which name on the Overview turns into the title of the page being opened.
import { useViewTransitionState } from 'react-router';
import type { Workload } from '../api/types';

/**
 * Whether the name that leads to `href` is the one that moves. The router
 * matches an address whatever its case, and two elements with one name stop the
 * movement: of names that differ only in case, none moves.
 */
export function useMorph(href: string, alone: boolean): boolean {
    return useViewTransitionState(href) && alone;
}

/** Says whether no other workload has a name in another case. */
export function aloneAmong(workloads: Workload[]) {
    const names = workloads.map(item => item.name.toLowerCase());
    return (name: string) =>
        names.indexOf(name.toLowerCase()) === names.lastIndexOf(name.toLowerCase());
}
