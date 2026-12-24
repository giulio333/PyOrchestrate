// The name of a line: what a screen reader says, and what the headline tells.
import { time } from '../ui/format';
import type { Run } from './runs';

function moment(run: Run, now: number): string {
    if (run.to === null) {
        return run.from === null ? 'running' : `running since ${time(run.from, now)}`;
    }
    const at = `${run.outcome ?? 'stopped'} at ${time(run.to, now)}`;
    return run.outcome === 'failed' && run.reason ? `${at}, ${run.reason}` : at;
}

/** `collector, revision 5, running since 14:07`; `now` is the engine's. */
export function runName(run: Run, workload: string, isJob: boolean, now: number): string {
    const revision = isJob || run.revision === null ? '' : `revision ${run.revision}, `;
    return `${workload}, ${revision}${moment(run, now)}`;
}
