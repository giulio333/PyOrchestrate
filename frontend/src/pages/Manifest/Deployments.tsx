// The Deployments: which agent, how many replicas, and with what configuration.
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import pages from '../Overview.module.css';
import { Adder } from './Adder';
import { changeAgent, lookUp, number, removeDeployment, setInCode, setString, setText } from './edits';
import { placeOf } from './entries';
import { allInCode } from './fields';
import { Action, ChoiceField, Resource, Row, Section, TextField } from './Parts';
import { SettingField } from './SettingField';
import { useDraft } from './useDraft';
import { hintedSettings, readyHint, wasHint } from './words';
import { Fact } from '../../ui/Fact';

const options = (names: string[]) => names.map(name => ({ value: name, label: name }));

function Deployment({ live, view, name, workload }: {
    live: ManifestState; view: ManifestView; name: string; workload?: Workload;
}) {
    const { store, state } = useDraft();
    const item = lookUp(view.deployments, name) ?? {};
    const old = lookUp(live.view.deployments, name);
    const [agent, replicas] = [String(item.agent), String(item.replicas)];
    const path = (field: string) => ['deployments', name, field];
    return (
        <Resource name={name} place={placeOf('deployments', name)} action={(
            <Action name={`Remove Deployment ${name}`}
                onPress={() => void store.edit(removeDeployment(name, live))}>
                Remove
            </Action>
        )}>
            <Row>
                <ChoiceField path={path('agent')} label="Agent" name={`${name} agent`} value={agent}
                    hint={wasHint(old && String(old.agent), agent)}
                    options={options(Object.keys(live.agents))}
                    build={chosen => changeAgent('deployments', name, chosen, live.agents)} />
            </Row>
            <Row>
                <TextField path={path('replicas')} label="Replicas" name={`${name} replicas`}
                    value={replicas} numeric build={text => () => [number(path('replicas'), text)]}
                    hint={wasHint(old && String(old.replicas), replicas) || readyHint(workload)} />
            </Row>
            {hintedSettings(live, view, name, state.overriding).map(({ row, hint }) => (
                <SettingField key={row.field} section="deployments" name={name} row={row}
                    hint={hint} />
            ))}
            {allInCode(live, name) && (
                <Fact label="Other fields" hint="Set in code">Or the defaults of the class</Fact>
            )}
            {setInCode(live.code_only, 'deployments', name, 'plugin').length > 0 && (
                <Fact label="Plugin" hint="Set in code">Not shown</Fact>
            )}
        </Resource>
    );
}

export function Deployments({ live, view, workloads }: {
    live: ManifestState; view: ManifestView; workloads: Workload[];
}) {
    const agents = Object.keys(live.agents);
    return (
        <Section title="Deployments" place={placeOf('deployments')}>
            {Object.keys(view.deployments ?? {}).map(name => (
                <Deployment key={name} live={live} view={view} name={name}
                    workload={workloads.find(item =>
                        item.workload_type === 'deployment' && item.name === name)} />
            ))}
            {agents.length ? (
                <Adder title="New Deployment" label="Add Deployment"
                    parts={[{ label: 'Name', name: 'New Deployment name' },
                        { label: 'Agent', name: 'New Deployment agent', options: options(agents) }]}
                    taken={now => Object.keys(now.deployments ?? {})}
                    add={(name, agent) => () => [
                        setString(['deployments', name!, 'agent'], agent!),
                        setText(['deployments', name!, 'replicas'], '1'),
                    ]} />
            ) : <p className={pages.hint}>No agent class is available to add a Deployment.</p>}
        </Section>
    );
}
