// What a Deployment or a Job is for, in the words of whoever manages it.
import type { ManifestState, ManifestView, SettingsView } from '../../api/types';
import { describeAs, lookUp, type Workloads } from './edits';
import { Row, TextField } from './Parts';
import { wasHint } from './words';

const textIn = (view: ManifestView, section: Workloads, name: string) => {
    const item = lookUp<SettingsView>(view[section], name);
    return item && String(item.description ?? '');
};

export function Description({ live, view, section, name }: {
    live: ManifestState; view: ManifestView; section: Workloads; name: string;
}) {
    const text = textIn(view, section, name) ?? '';
    return (
        <Row>
            <TextField path={[section, name, 'description']} label="Description"
                name={`${name} description`} value={text} placeholder="What it is for"
                build={next => describeAs(section, name, next)}
                hint={wasHint(textIn(live.view, section, name), text)} />
        </Row>
    );
}
