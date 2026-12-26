// The orchestrator itself, and the Jobs, which are edited only in the YAML.
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import { Fact } from '../../ui/Fact';
import pages from '../Overview.module.css';
import { number, remove } from './edits';
import { placeOf } from './entries';
import { Row, Section, TextField } from './Parts';
import { jobState, wasHint } from './words';

export function Capacity({ live, view }: { live: ManifestState; view: ManifestView }) {
    const path = ['orchestrator', 'maxWorkers'];
    const slots = ({ orchestrator }: ManifestView) => String(orchestrator?.maxWorkers ?? '');
    // The Routes set in code are told among the others.
    const inCode = live.code_only.filter(item => item.path[0] === 'orchestrator'
        || (item.path[0] === 'gateway' && item.path[1] !== 'routes'));
    return (
        <Section title="Orchestrator" place={placeOf('orchestrator')}>
            <Row>
                <TextField path={path} label="Worker slots" name="Worker slots" numeric
                    value={slots(view)} hint={wasHint(slots(live.view), slots(view))}
                    build={text => () => [text === '' ? remove(path) : number(path, text)]} />
            </Row>
            {inCode.length > 0 && (
                <p className={pages.hint}>
                    Also set in code: {inCode.map(item => item.path.join('.')).join(', ')}
                </p>
            )}
        </Section>
    );
}

export function Jobs({ workloads }: { workloads: Workload[] }) {
    const jobs = workloads.filter(item => item.workload_type === 'job');
    if (!jobs.length) return null;
    return (
        <Section title="Jobs" place={placeOf('jobs')}>
            {jobs.map(item => (
                <Fact key={item.name} label={item.name} hint="Read only">{jobState(item)}</Fact>
            ))}
        </Section>
    );
}
