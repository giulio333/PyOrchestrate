// What a workload is made of: its settings, the agent being the first, or the agent alone.
import { useClasses } from '../api/queries';
import type { EngineState } from '../api/state';
import type { Workload } from '../api/types';
import { ClassRow } from './Agents/List';
import { currentClass } from './Agents/words';
import pages from './Overview.module.css';
import { Settings } from './Settings';

export function AgentOf({ data, workload }: { data: EngineState; workload: Workload }) {
    const entry = currentClass(useClasses(data).data, workload.name);
    const box = entry ? (
        <section aria-labelledby="agent">
            <h2 id="agent" className={pages.heading}>Agent</h2>
            <div className={pages.rows}>
                {/* The title of this page is what turns into the one of the next. */}
                <ClassRow entry={entry} name={entry.name} alone={false} />
            </div>
        </section>
    ) : null;
    // The settings of a Job are not shown yet.
    if (workload.workload_type === 'job') return box;
    return (
        <Settings instance={data.instance} workload={workload} agent={entry} otherwise={box} />
    );
}
