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

/** The address with those values, '' for none. An agent goes with its workload. */
export function withFilters(
    before: URLSearchParams, values: Partial<LogFilters>,
): URLSearchParams {
    const next = new URLSearchParams(before);
    if (values.workload !== undefined) next.delete('agent');
    for (const name of NAMES) {
        const value = values[name];
        if (value) next.set(name, value);
        else if (value !== undefined) next.delete(name);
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
