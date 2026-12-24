// The Routes: the addresses of the HTTP gateway, and what can be called there.
import { useState } from 'react';
import type { ManifestState, ManifestView, RouteView } from '../../api/types';
import { Check } from '../../ui/Check';
import { Fact } from '../../ui/Fact';
import pages from '../Overview.module.css';
import { Adder } from './Adder';
import {
    addRoute, lookUp, removeRoutes, routeEdit, routesOf, setInCode, setString,
} from './edits';
import styles from './Manifest.module.css';
import { Action, ChoiceField, Resource, Row, Section, TextField } from './Parts';
import { follow, type Known } from './routeIds';
import { useDraft } from './useDraft';
import { useSent } from './useSent';
import { wasHint } from './words';

const options = (names: string[]) => names.map(name => ({ value: name, label: name }));

function Capability({ address, name, checked, names }: {
    address: string; name: string; checked: boolean; names: string[];
}) {
    const [shown, send] = useSent(checked);
    const build = (on: boolean) => routeEdit(address, (place, route) => [{
        op: 'set', path: [...place, 'capabilities'],
        strings: names.filter(other =>
            (other === name ? on : (route.capabilities ?? []).map(String).includes(other))),
    }]);
    return <Check checked={shown} onChange={on => void send(on, build(on))}>{name}</Check>;
}

/** Those without side effects that the agent of the Service has, and those chosen. */
function capabilitiesOf(live: ManifestState, view: ManifestView, route: RouteView) {
    const workload = lookUp(view.services, String(route.service))?.workload;
    const agent = lookUp(view.deployments, String(workload))?.agent;
    const declared = Object.entries(lookUp(live.agents, String(agent))?.capabilities ?? {})
        .filter(([, effects]) => !effects).map(([name]) => name);
    const chosen = (route.capabilities ?? []).map(String);
    return { chosen, names: [...new Set([...declared, ...chosen])] };
}

function Route({ live, view, route }: {
    live: ManifestState; view: ManifestView; route: RouteView;
}) {
    const { store } = useDraft();
    const address = String(route.path);
    const service = String(route.service);
    const old = routesOf(live.view).find(other => String(other.path) === address);
    const { chosen, names } = capabilitiesOf(live, view, route);
    const set = (field: string) => (text: string) =>
        routeEdit(address, place => [setString([...place, field], text)]);
    return (
        <Resource name={address} action={(
            <Action name={`Remove Route ${address}`} onPress={() => void store.edit(now =>
                removeRoutes(now, live.code_only, other => String(other?.path) === address))}>
                Remove
            </Action>
        )}>
            <Row>
                <TextField path={['gateway', 'routes', address, 'path']} label="Path"
                    name={`Route ${address} path`} value={address} build={set('path')} />
            </Row>
            <Row>
                <ChoiceField label="Service" name={`Route ${address} service`} value={service}
                    options={options(Object.keys(view.services ?? {}))} build={set('service')}
                    hint={wasHint(old && String(old.service), service)} />
            </Row>
            <Fact label="Capabilities" hint={chosen.length ? '' : 'Pick at least one'}>
                <span className={styles.checks}>
                    {names.map(name => (
                        <Capability key={name} address={address} name={name} names={names}
                            checked={chosen.includes(name)} />
                    ))}
                </span>
            </Fact>
        </Resource>
    );
}

export function Routes({ live, view }: { live: ManifestState; view: ManifestView }) {
    const routes = routesOf(view);
    const inCode = setInCode(live.code_only, 'gateway', 'routes');
    const services = options(Object.keys(view.services ?? {}));
    const [known, setKnown] = useState<Known[]>([]);
    const ids = follow(known, routes.map(route => String(route?.path)));
    if (ids !== known) setKnown(ids);
    return (
        <Section title="Routes">
            {routes.map((route, i) => (
                <Route key={ids[i]!.id} live={live} view={view} route={route} />
            ))}
            {inCode.map(({ path, text }) => (
                <Fact key={path.join()} label={path[2] ?? ''} hint="Set in code">Calls {text}</Fact>
            ))}
            {view.gateway && services.length > 0 && (
                <Adder title="New Route" label="Add Route"
                    parts={[{ label: 'Path', name: 'New Route path' },
                        { label: 'Service', name: 'New Route Service', options: services }]}
                    taken={now => routesOf(now).map(route => String(route?.path))}
                    add={(path, service) => addRoute(path!, service!)} />
            )}
            {!view.gateway && !inCode.length && (
                <p className={pages.hint}>
                    The HTTP gateway is off. Turning it on needs a restart.
                </p>
            )}
        </Section>
    );
}
