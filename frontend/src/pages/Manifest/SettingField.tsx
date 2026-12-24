// One field of the configuration of a Deployment, wherever its value comes from.
import { useState } from 'react';
import type { ManifestState } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { replaceReference, takeFrom, valueEdits } from './edits';
import { keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';
import { settingHint } from './words';

const BOOLEANS = [
    { value: '', label: 'Class default' }, { value: 'true', label: 'true' },
    { value: 'false', label: 'false' },
];

interface Props { live: ManifestState; deployment: string; row: SettingRow }

/** What can be typed, or chosen when it is true or false. */
function ValueField({ deployment, row, hint }: {
    deployment: string; row: Extract<SettingRow, { is: 'value' }>; hint: string;
}) {
    const { field, kind, value } = row;
    const path = ['deployments', deployment, 'config', field];
    const build = (text: string) => () => valueEdits(path, kind, value, text);
    const common = { label: field, name: `${deployment} ${field}`, value: textOf(value), hint, build };
    if (kind === 'boolean' && (!value || ['true', 'false'].includes(textOf(value)))) {
        // What the select says already is not said again beside it.
        return <ChoiceField {...common} options={BOOLEANS}
            hint={hint === 'Class default' ? '' : hint} />;
    }
    return <TextField {...common} path={path} placeholder={value && 'Empty'} />;
}

function Sources({ deployment, field, onChoose }: {
    deployment: string; field: string; onChoose: (map: string, key: string) => void;
}) {
    const sources = sourcesOf(viewOf(useDraft().state));
    return (
        <Select label={field} name={`ConfigMap for ${deployment} ${field}`} value=""
            options={[{ value: '', label: 'Pick a value of a ConfigMap' }, ...sources.map(({ map, key }, i) => (
                { value: String(i), label: `${map}.${key}` }))]}
            onChange={chosen => {
                const source = sources[Number(chosen)];
                if (chosen && source) onChoose(source.map, source.key);
            }} />
    );
}

export function SettingField({ live, deployment, row }: Props) {
    const { store, state } = useDraft();
    const { field } = row;
    const [picking, setPicking] = useState(false);
    const { box, want } = useFocusOn(`${row.is} ${picking}`);
    const view = viewOf(state);
    const hint = settingHint(live, view, deployment, field, state.overriding);
    const label = `${deployment} ${field}`;
    const key = keyOf(['deployments', deployment, 'config', field]);
    const change = async (build: Parameters<typeof store.edit>[0]) => {
        want();
        if (await store.edit(build)) setPicking(false);
        else want(false);
    };
    const own = (on: boolean) => { want(); store.dispatch({ type: 'overridden', key, on }); };
    const instead = (onPress: () => void) => (
        <Action name={`Use a value for ${label}`} onPress={onPress}>Use a value instead</Action>
    );
    if (row.is === 'reference') {
        const { value } = row;
        return (
            <div ref={box}>
                <Row actions={value && instead(
                    () => void change(() => replaceReference(deployment, field, value)))}>
                    <Field label={field} name={label} value={row.source} hint={hint} />
                </Row>
            </div>
        );
    }
    if (row.is === 'code') {
        return (
            <div ref={box}>
                <Row actions={row.replaceable && instead(() => own(true))}>
                    <Fact label={field} hint={hint}>{row.text ?? 'Not shown'}</Fact>
                </Row>
            </div>
        );
    }
    const canTake = row.kind !== null && !row.inCode && sourcesOf(view).length > 0;
    return (
        <div ref={box}>
            <Row actions={<>
                {row.inCode && (
                    <Action name={`Keep the value of ${label}`} onPress={() => own(false)}>
                        Keep the one set in code
                    </Action>
                )}
                {canTake && (
                    <Action name={picking ? `Write ${label} here` : `Take ${label} from a ConfigMap`}
                        onPress={() => { want(); setPicking(!picking); }}>
                        {picking ? 'Write it here' : 'Take from a ConfigMap'}
                    </Action>
                )}
            </>}>
                {canTake && picking
                    ? <Sources deployment={deployment} field={field}
                        onChoose={(map, source) => void change(takeFrom(deployment, field, map, source))} />
                    : <ValueField deployment={deployment} row={row} hint={hint} />}
            </Row>
        </div>
    );
}
