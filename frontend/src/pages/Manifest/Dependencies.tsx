// The workloads that a Deployment or a Job waits for before it starts.
import type { ManifestState, ManifestView } from '../../api/types';
import { Check } from '../../ui/Check';
import { Fact } from '../../ui/Fact';
import { Summary } from '../../ui/Summary';
import { dependOn, type Workloads } from './edits';
import { dependenciesOf } from './fields';
import styles from './Manifest.module.css';
import { Row } from './Parts';
import { useKept } from './useSent';
import { listed, wasHint } from './words';

interface Of { live: ManifestState; view: ManifestView; section: Workloads; name: string }

function Dependency({ section, name, on, checked, order }: Pick<Of, 'section' | 'name'> & {
    /** The workload it may depend on. */
    on: string; checked: boolean; order: string[];
}) {
    const path = [section, name, 'dependsOn', on];
    const { held, give, leave, error } = useKept(path, String(checked), next =>
        dependOn(section, name, on, next === 'true', order));
    return (
        <Check checked={held === 'true'} onChange={next => void give(String(next))}
            onLeave={leave} error={error}>
            {on}
        </Check>
    );
}

/** Folded: with many workloads, as many checkboxes in each of them would be the page. */
export function DependsOn({ live, view, section, name }: Of) {
    const { chosen, was, names, order } = dependenciesOf(live, view, section, name);
    if (!names.length) return null;
    const said = listed(chosen);
    return (
        <Row>
            <Fact label="Depends on" name={`${name} depends on`}
                hint={wasHint(was && listed(was), said)}>
                <details className={styles.folded}>
                    <Summary name={`${name} depends on: ${said}`}>{said}</Summary>
                    <span className={styles.checks}>
                        {names.map(on => (
                            <Dependency key={on} section={section} name={name} on={on}
                                checked={chosen.includes(on)} order={order} />
                        ))}
                    </span>
                </details>
            </Fact>
        </Row>
    );
}
