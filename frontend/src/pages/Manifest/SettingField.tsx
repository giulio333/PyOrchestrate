// One field of the configuration of a Deployment, wherever its value comes from.
import { useState } from 'react';
import type { ManifestState } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { type Build, replaceReference, takeFrom, valueEdits } from './edits';
import { keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';
import { settingHint } from './words';

const BOOLEANS = [
    { value: '', label: 'Class default' }, { value: 'true', label: 'true' },
    { value: 'false', label: 'false' },
];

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

/** What is done to where the value comes from; the control it brings gets the focus. */
function useOrigin(deployment: string, row: SettingRow) {
    const { store } = useDraft();
    const [picking, setPicking] = useState(false);
    const { box, want } = useFocusOn(`${row.is} ${picking}`);
    const key = keyOf(['deployments', deployment, 'config', row.field]);
    return {
        box, picking,
        pick: (on: boolean) => { want(); setPicking(on); },
        change: async (build: Build) => {
            want();
            if (await store.edit(build)) setPicking(false);
            else want(false);
        },
        takeOver: (on: boolean) => { want(); store.dispatch({ type: 'overridden', key, on }); },
    };
}

type Origin = ReturnType<typeof useOrigin>;

/** The value typed here, or the ConfigMap to take it from instead. */
function Editable({ deployment, row, hint, origin }: {
    deployment: string; row: Extract<SettingRow, { is: 'value' }>; hint: string; origin: Origin;
}) {
    const { field } = row;
    const label = `${deployment} ${field}`;
    const canTake = row.kind !== null && !row.inCode
        && sourcesOf(viewOf(useDraft().state)).length > 0;
    const picking = canTake && origin.picking;
    return (
        <Row actions={<>
            {row.inCode && (
                <Action name={`Keep the value of ${label}`} onPress={() => origin.takeOver(false)}>
                    Keep the one set in code
                </Action>
            )}
            {canTake && (
                <Action name={picking ? `Write ${label} here` : `Take ${label} from a ConfigMap`}
                    onPress={() => origin.pick(!picking)}>
                    {picking ? 'Write it here' : 'Take from a ConfigMap'}
                </Action>
            )}
        </>}>
            {picking
                ? <Sources deployment={deployment} field={field} onChoose={(map, key) =>
                    void origin.change(takeFrom(deployment, field, map, key))} />
                : <ValueField deployment={deployment} row={row} hint={hint} />}
        </Row>
    );
}

export function SettingField({ live, deployment, row }: {
    live: ManifestState; deployment: string; row: SettingRow;
}) {
    const { state } = useDraft();
    const { field } = row;
    const origin = useOrigin(deployment, row);
    const hint = settingHint(live, viewOf(state), deployment, field, state.overriding);
    const label = `${deployment} ${field}`;
    const instead = (onPress: () => void) => (
        <Action name={`Use a value for ${label}`} onPress={onPress}>Use a value instead</Action>
    );
    const value = row.is === 'reference' ? row.value : undefined;
    return (
        <div ref={origin.box}>
            {row.is === 'reference' && (
                <Row actions={value && instead(
                    () => void origin.change(() => replaceReference(deployment, field, value)))}>
                    <Field label={field} name={label} value={row.source} hint={hint} />
                </Row>
            )}
            {row.is === 'code' && (
                <Row actions={row.replaceable && instead(() => origin.takeOver(true))}>
                    <Fact label={field} hint={hint}>{row.text ?? 'Not shown'}</Fact>
                </Row>
            )}
            {row.is === 'value' && (
                <Editable deployment={deployment} row={row} hint={hint} origin={origin} />
            )}
        </div>
    );
}
