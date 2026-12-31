// The Deployments: which agent, how many replicas, and with what configuration.
import type { ManifestState, ManifestView, Workload } from '../../api/types';
import pages from '../Overview.module.css';
import { Adder } from './Adder';
import { DependsOn } from './Dependencies';
import { Description } from './Description';
import { lookUp, number, removeDeployment, setString, setText } from './edits';
import { placeOf } from './entries';
import { Action, Resource, Row, Section, TextField } from './Parts';
import { AgentField, options, Settings } from './Settings';
import { ofDeployment } from './summaries';
import { useDraft } from './useDraft';
import { namesInUse, readyHint, wasHint } from './words';

function Deployment({ live, view, name, workload }: {
    live: ManifestState; view: ManifestView; name: string; workload?: Workload;
}) {
    const { store } = useDraft();
    const old = lookUp(live.view.deployments, name);
    const item = lookUp(view.deployments, name) ?? {};
    const replicas = String(item.replicas);
    const path = ['deployments', name, 'replicas'];
    const of = { live, view, section: 'deployments', name } as const;
    return (
        <Resource name={name} summary={ofDeployment(item)} place={placeOf('deployments', name)}
            action={(
                <Action name={`Remove Deployment ${name}`}
                    onPress={() => void store.edit(removeDeployment(name, live))}>
                    Remove Deployment
                </Action>
            )}>
            <Description {...of} />
            <AgentField {...of} />
            <Row>
                <TextField path={path} label="Replicas" name={`${name} replicas`}
                    value={replicas} numeric build={text => () => [number(path, text)]}
                    hint={wasHint(old && String(old.replicas), replicas) || readyHint(workload)} />
            </Row>
            <DependsOn {...of} />
            <Settings {...of} />
        </Resource>
    );
}

export function Deployments({ live, view, workloads }: {
    live: ManifestState; view: ManifestView; workloads: Workload[];
}) {
    const { store } = useDraft();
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
                    taken={now => namesInUse(store.state, now, workloads)}
                    add={(name, agent) => () => [
                        setString(['deployments', name!, 'agent'], agent!),
                        setText(['deployments', name!, 'replicas'], '1'),
                    ]} />
            ) : <p className={pages.hint}>No agent class is available to add a Deployment.</p>}
        </Section>
    );
}
