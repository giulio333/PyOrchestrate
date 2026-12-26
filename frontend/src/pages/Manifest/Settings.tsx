// What a Deployment and a Job have in common: an agent class, and what it is given.
import type { ManifestState, ManifestView } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { changeAgent, lookUp, setInCode, type Workloads } from './edits';
import { allInCode } from './fields';
import { ChoiceField, Row } from './Parts';
import { SettingField } from './SettingField';
import { useDraft } from './useDraft';
import { hintedSettings, wasHint } from './words';

export const options = (names: string[]) => names.map(name => ({ value: name, label: name }));

interface Of { live: ManifestState; view: ManifestView; section: Workloads; name: string }

export function AgentField({ live, view, section, name }: Of) {
    const agent = String(lookUp<{ agent?: unknown }>(view[section], name)?.agent);
    const old = lookUp<{ agent?: unknown }>(live.view[section], name);
    return (
        <Row>
            <ChoiceField path={[section, name, 'agent']} label="Agent" name={`${name} agent`}
                value={agent} hint={wasHint(old && String(old.agent), agent)}
                options={options(Object.keys(live.agents))}
                build={chosen => changeAgent(section, name, chosen, live.agents)} />
        </Row>
    );
}

export function Settings({ live, view, section, name }: Of) {
    const { overriding } = useDraft().state;
    return (
        <>
            {hintedSettings(live, view, name, overriding, section).map(({ row, hint }) => (
                <SettingField key={row.field} section={section} name={name} row={row} hint={hint} />
            ))}
            {allInCode(live, name, section) && (
                <Fact label="Other fields" hint="Set in code">Or the defaults of the class</Fact>
            )}
            {setInCode(live.code_only, section, name, 'plugin').length > 0 && (
                <Fact label="Plugin" hint="Set in code">Not shown</Fact>
            )}
        </>
    );
}
