// Values shared by several Deployments. They have no type but the one they were given.
import type { ManifestState, ManifestView, Setting } from '../../api/types';
import { Adder } from './Adder';
import { typedValue } from './adding';
import { addValue, lookUp, newValue, type ReadAs, remove, valueEdits } from './edits';
import { placeOf } from './entries';
import { textOf } from './fields';
import { Action, Removable, Resource, Row, Section, TextField } from './Parts';
import { ofConfigMap } from './summaries';
import { useDraft } from './useDraft';
import { wasHint } from './words';

function Value({ map, name, value, was }: {
    map: string; name: string; value: Setting; was?: Setting;
}) {
    const { store } = useDraft();
    const path = ['configMaps', map, name];
    return (
        <Removable>
            <Row actions={(
                <Action name={`Remove ${name} from ${map}`}
                    onPress={() => void store.edit(() => [remove(path)])}>
                    Remove
                </Action>
            )}>
                <TextField path={path} label={name} name={`${map} ${name}`} value={textOf(value)}
                    build={text => valueEdits(path, null, text)} placeholder="Empty"
                    hint={wasHint(was && textOf(was), textOf(value))} />
            </Row>
        </Removable>
    );
}

export function ConfigMaps({ live, view }: { live: ManifestState; view: ManifestView }) {
    const { store } = useDraft();
    const maps = view.configMaps ?? {};
    return (
        <Section title="ConfigMaps" place={placeOf('configMaps')}>
            {Object.entries(maps).map(([map, values]) => (
                <Resource key={map} name={map} summary={ofConfigMap(values)}
                    place={placeOf('configMaps', map)} action={(
                        <Action name={`Remove ConfigMap ${map}`}
                            onPress={() => void store.edit(() => [remove(['configMaps', map])])}>
                            Remove ConfigMap
                        </Action>
                    )}>
                    {Object.entries(values).map(([name, value]) => (
                        <Value key={name} map={map} name={name} value={value}
                            was={lookUp(lookUp(live.view.configMaps, map), name)} />
                    ))}
                    <Adder title="New value" label="Add value" name={`Add value to ${map}`}
                        parts={[{ label: 'Key', name: `New key of ${map}` },
                            ...typedValue(`New value of ${map}`)]}
                        taken={now => Object.keys(lookUp(now.configMaps, map) ?? {})}
                        add={(key, value, as) => addValue(map, key!, value!, as as ReadAs)} />
                </Resource>
            ))}
            <Adder title="New ConfigMap" label="Add ConfigMap"
                parts={[{ label: 'Name', name: 'New ConfigMap name' },
                    { label: 'First key', name: 'New ConfigMap first key' },
                    ...typedValue('New ConfigMap value')]}
                taken={now => Object.keys(now.configMaps ?? {})}
                add={(map, key, value, as) => () =>
                    [newValue(['configMaps', map!, key!], value!, as as ReadAs)]} />
        </Section>
    );
}
