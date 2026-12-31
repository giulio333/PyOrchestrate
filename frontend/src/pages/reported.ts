// What the agents of a workload report of their work, as the cells of a table.
import type { ReportedReplica } from '../api/types';
import { ago } from './Map/sentences';

export interface Column {
    name: string;
    description: string | null;
}

/** Every field that a replica has: those of two versions of an agent may differ. */
export function columnsOf(replicas: ReportedReplica[]): Column[] {
    const columns = new Map<string, Column>();
    for (const { name, description } of replicas.flatMap(({ fields }) => fields)) {
        columns.set(name, { name, description: columns.get(name)?.description ?? description });
    }
    return [...columns.values()];
}

/** Whether the field is a figure, which some replicas may not have yet. */
export const isFigure = (replicas: ReportedReplica[], name: string): boolean =>
    replicas.some(({ values }) => Object.hasOwn(values, name) && typeof values[name] === 'number');

const WHOLE = new Intl.NumberFormat('en-US');
const DECIMAL = new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 });

/** `18,204` and `0.333`: one too small or too large to be read like this is as it is. */
function figure(value: number): string {
    const size = Math.abs(value);
    if (size >= 1e15 || (size > 0 && size < 0.001)) return String(value);
    return (Number.isInteger(value) ? WHOLE : DECIMAL).format(value);
}

/** Empty where the replica does not have the field, which is not the same as `null`. */
export function cellOf({ values }: ReportedReplica, name: string): string {
    // Not `in`: a field may be called as something every object has.
    if (!Object.hasOwn(values, name)) return '';
    const value = values[name]!;
    return typeof value === 'number' ? figure(value) : String(value);
}

/** `Now`, `20 min ago`, or `20 min ago, ended` for the last words of an attempt. */
export const saidAt = ({ at, ended }: ReportedReplica, now: number): string =>
    `${ago(at, now)}${ended ? ', ended' : ''}`;
