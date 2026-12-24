// The filters of the Logs page, kept in the address.
import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router';
import type { LogFilters } from '../../api/logs';

const LEVELS = ['info', 'warning', 'error'] as const;
const NAMES = ['workload', 'agent', 'level', 'text'] as const;

export function filtersOf(params: URLSearchParams): LogFilters {
    const of = (name: string) => params.get(name) ?? '';
    return {
        workload: of('workload'), agent: of('agent'), text: of('text'),
        level: LEVELS.find(level => level === of('level')) ?? '',
    };
}

export const sameFilters = (one: LogFilters, other: LogFilters) =>
    NAMES.every(name => one[name] === other[name]);

/** The address with those values, '' for none. An agent goes with its workload. */
export function withFilters(
    before: URLSearchParams, values: Partial<LogFilters>,
): URLSearchParams {
    const next = new URLSearchParams(before);
    const chosen = {
        ...filtersOf(before), ...(values.workload !== undefined && { agent: '' }), ...values,
    };
    for (const name of NAMES) {
        // Always in one order: the same lines have one address.
        next.delete(name);
        if (chosen[name]) next.set(name, chosen[name]);
    }
    return next;
}

/** Where the lines that match are shown. */
export function logsHref(filters: Partial<LogFilters>): string {
    const search = withFilters(new URLSearchParams(), filters).toString();
    return search ? `/logs?${search}` : '/logs';
}

export function useLogFilters() {
    const [params, setParams] = useSearchParams();
    const search = params.toString();
    const filters = useMemo(() => filtersOf(new URLSearchParams(search)), [search]);
    const set = useCallback((values: Partial<LogFilters>, replace = false) => {
        // From the address itself: what is drawn may be a change behind it.
        const before = new URLSearchParams(window.location.search);
        const next = withFilters(before, values);
        if (next.toString() !== before.toString()) setParams(next, { replace });
    }, [setParams]);
    return { filters, set };
}
