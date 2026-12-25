// The Services: a name for the replicas of a Deployment, for the Routes to use.
import type { ManifestState, ManifestView } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { Adder } from './Adder';
import { lookUp, removeServices, setInCode, setString } from './edits';
import { placeOf } from './entries';
import { Action, ChoiceField, Resource, Row, Section } from './Parts';
import { useDraft } from './useDraft';
import { wasHint } from './words';

const options = (names: string[]) => names.map(name => ({ value: name, label: name }));

export function Services({ live, view }: { live: ManifestState; view: ManifestView }) {
    const { store } = useDraft();
    const deployments = options(Object.keys(view.deployments ?? {}));
    return (
        <Section title="Services" place={placeOf('services')}>
            {Object.entries(view.services ?? {}).map(([name, { workload }]) => {
                const path = ['services', name, 'workload'];
                const old = lookUp(live.view.services, name);
                return (
                    <Resource key={name} name={name} place={placeOf('services', name)} action={(
                        <Action name={`Remove Service ${name}`} onPress={() => void store.edit(
                            now => removeServices(now, live, [name]))}>
                            Remove
                        </Action>
                    )}>
                        <Row>
                            <ChoiceField path={path} label="Deployment" name={`${name} workload`}
                                value={String(workload)} options={deployments}
                                hint={wasHint(old && String(old.workload), String(workload))}
                                build={chosen => () => [setString(path, chosen)]} />
                        </Row>
                    </Resource>
                );
            })}
            {setInCode(live.code_only, 'services').map(({ path, text }) => (
                <Fact key={path.join()} label={path[1] ?? ''} hint="Set in code">Calls {text}</Fact>
            ))}
            {deployments.length > 0 && (
                <Adder title="New Service" label="Add Service"
                    parts={[{ label: 'Name', name: 'New Service name' }, {
                        label: 'Deployment', name: 'New Service Deployment', options: deployments,
                    }]}
                    taken={now => Object.keys(now.services ?? {})}
                    add={(name, deployment) => () =>
                        [setString(['services', name!, 'workload'], deployment!)]} />
            )}
        </Section>
    );
}
