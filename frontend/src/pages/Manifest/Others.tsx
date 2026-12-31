// The orchestrator itself.
import type { ManifestState, ManifestView } from '../../api/types';
import pages from '../Overview.module.css';
import { number, remove } from './edits';
import { placeOf } from './entries';
import { Controls, Row, Section, TextField } from './Parts';
import { wasHint } from './words';

export function Capacity({ live, view }: { live: ManifestState; view: ManifestView }) {
    const path = ['orchestrator', 'maxWorkers'];
    const slots = ({ orchestrator }: ManifestView) => String(orchestrator?.maxWorkers ?? '');
    // The Routes set in code are told among the others.
    const inCode = live.code_only.filter(item => item.path[0] === 'orchestrator'
        || (item.path[0] === 'gateway' && item.path[1] !== 'routes'));
    return (
        <Section title="Orchestrator" place={placeOf('orchestrator')}>
            <Controls>
                <Row>
                    <TextField path={path} label="Worker slots" name="Worker slots" numeric
                        value={slots(view)} hint={wasHint(slots(live.view), slots(view))}
                        build={text => () => [text === '' ? remove(path) : number(path, text)]} />
                </Row>
            </Controls>
            {inCode.length > 0 && (
                <p className={pages.hint}>
                    Also set in code: {inCode.map(item => item.path.join('.')).join(', ')}
                </p>
            )}
        </Section>
    );
}
