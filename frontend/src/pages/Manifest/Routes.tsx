// The Routes: the addresses of the HTTP gateway, and what can be called there.
import type { ManifestState, ManifestView, RouteView } from '../../api/types';
import { Check } from '../../ui/Check';
import { Fact } from '../../ui/Fact';
import pages from '../Overview.module.css';
import { Adder } from './Adder';
import {
    addRoute, removeRoute, renameRoute, routeEdit, routesOf, setInCode, setString,
} from './edits';
import { placeOf } from './entries';
import { capabilitiesOf } from './fields';
import styles from './Manifest.module.css';
import { Action, ChoiceField, InCode, Resource, Row, Section, TextField } from './Parts';
import { type Known, matched } from './routeIds';
import { ofRoute } from './summaries';
import { useDraft } from './useDraft';
import { useKept } from './useSent';
import { wasHint } from './words';

const options = (names: string[]) => names.map(name => ({ value: name, label: name }));

function Capability({ known, name, checked, names }: {
    known: Known; name: string; checked: boolean; names: string[];
}) {
    const path = ['gateway', 'routes', known.id, 'capabilities', name];
    const { held, give, leave, error } = useKept(path, String(checked), on =>
        routeEdit(known, (place, route) => [{
            op: 'set', path: [...place, 'capabilities'],
            strings: names.filter(other => (other === name ? on === 'true'
                : (route.capabilities ?? []).map(String).includes(other))),
        }]));
    return (
        <Check checked={held === 'true'} onChange={on => void give(String(on))} onLeave={leave}
            error={error}>
            {name}
        </Check>
    );
}

function Route({ live, view, route, known }: {
    live: ManifestState; view: ManifestView; route: RouteView; known: Known;
}) {
    const { store } = useDraft();
    const { id, path: address } = known;
    const service = String(route.service);
    const old = routesOf(live.view).find(other => String(other.path) === address);
    const { chosen, names } = capabilitiesOf(live, view, route);
    const path = (field: string) => ['gateway', 'routes', id, field];
    return (
        <Resource name={address} summary={ofRoute(route)} place={placeOf('gateway', 'routes', id)}
            action={(
                <Action name={`Remove Route ${address}`}
                    onPress={() => void store.edit(removeRoute(known, live))}>
                    Remove Route
                </Action>
            )}>
            <Row>
                <TextField path={path('path')} label="Path" name={`Route ${address} path`}
                    value={address} build={text => renameRoute(known, text)} />
            </Row>
            <Row>
                <ChoiceField path={path('service')} label="Service"
                    name={`Route ${address} service`} value={service}
                    options={options(Object.keys(view.services ?? {}))}
                    build={chosen => routeEdit(known, place =>
                        [setString([...place, 'service'], chosen)])}
                    hint={wasHint(old && String(old.service), service)} />
            </Row>
            <Fact label="Capabilities" name={`Capabilities of ${address}`}
                hint={chosen.length ? '' : 'Pick at least one'}>
                <span className={styles.checks}>
                    {names.map(name => (
                        <Capability key={name} known={known} name={name} names={names}
                            checked={chosen.includes(name)} />
                    ))}
                </span>
            </Fact>
        </Resource>
    );
}

export function Routes({ live, view }: { live: ManifestState; view: ManifestView }) {
    const inCode = setInCode(live.code_only, 'gateway', 'routes');
    const services = options(Object.keys(view.services ?? {}));
    // Without Routes to list, the configuration does not name a gateway that runs.
    const { gateway } = live;
    // The same, unless the draft is a text that cannot be read: the form is then of others.
    const { known } = matched(useDraft().state.routes, view);
    return (
        <Section title="Routes" place={placeOf('gateway')}>
            {routesOf(view).map((route, i) => (
                <Route key={known[i]!.id} live={live} view={view} route={route} known={known[i]!} />
            ))}
            {inCode.map(({ path, text }) => (
                <InCode key={path.join()} name={path[2] ?? ''}>Calls {text}</InCode>
            ))}
            {gateway && services.length > 0 && (
                <Adder title="New Route" label="Add Route"
                    parts={[{ label: 'Path', name: 'New Route path' },
                        { label: 'Service', name: 'New Route Service', options: services }]}
                    taken={now => routesOf(now).map(route => String(route?.path))}
                    add={(path, service) => addRoute(path!, service!, gateway.port)} />
            )}
            {!gateway && (
                <p className={pages.hint}>
                    The HTTP gateway is off. Turning it on needs a restart.
                </p>
            )}
        </Section>
    );
}
