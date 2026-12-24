// One field of the configuration of a Deployment, wherever its value comes from.
import { useState } from 'react';
import type { ManifestState } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { replaceReference, takeFrom, valueEdits } from './edits';
import { canTake, keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';
import { useKept } from './useSent';
import { settingHint } from './words';

const BOOLEANS = [
    { value: '', label: 'Class default' }, { value: 'true', label: 'true' },
    { value: 'false', label: 'false' },
];
const NO_SOURCE = { value: '', label: 'Pick a value of a ConfigMap' };

const pathOf = (deployment: string, field: string, part = 'config') =>
    ['deployments', deployment, part, field];

/** What can be typed, or chosen when it is true or false. */
function ValueField({ deployment, row, hint }: {
    deployment: string; row: Extract<SettingRow, { is: 'value' }>; hint: string;
}) {
    const { field, kind, value } = row;
    const path = pathOf(deployment, field);
    const build = (text: string) => valueEdits(path, kind, text);
    const common = {
        path, label: field, name: `${deployment} ${field}`, value: textOf(value), hint, build,
    };
    if (kind === 'boolean' && (!value || ['true', 'false'].includes(textOf(value)))) {
        // What the select says already is not said again beside it.
        return <ChoiceField {...common} options={BOOLEANS}
            hint={hint === 'Class default' ? '' : hint} />;
    }
    return <TextField {...common} placeholder={value && 'Empty'} />;
}

/** `onGive` is told of each choice, which resolves to whether it was taken. */
function Sources({ deployment, field, onGive }: {
    deployment: string; field: string; onGive: (taken: Promise<boolean>) => void;
}) {
    const sources = sourcesOf(viewOf(useDraft().state)).map(({ map, key }) => (
        { value: JSON.stringify([map, key]), label: `${map}.${key}` }));
    const { held, waiting, give, leave, error } = useKept(
        pathOf(deployment, field, 'configRefs'), '',
        chosen => takeFrom(deployment, field, ...JSON.parse(chosen) as [string, string]));
    return (
        <Select label={field} name={`ConfigMap for ${deployment} ${field}`} value={held}
            // One on its way cannot be called back.
            options={waiting ? sources : [NO_SOURCE, ...sources]}
            onChange={chosen => onGive(give(chosen))} onLeave={leave} error={error} />
    );
}

/** What is done to where the value comes from; the control it brings gets the focus. */
function useOrigin(deployment: string, row: SettingRow) {
    const { store, state } = useDraft();
    const [asked, setAsked] = useState(false);
    const [own, source] = ['config', 'configRefs'].map(part =>
        keyOf(pathOf(deployment, row.field, part))) as [string, string];
    // A choice that was not taken is there to be corrected, also back from another page.
    const picking = canTake(viewOf(state), row) && (asked || source in state.refused);
    const { box, want } = useFocusOn(`${row.is} ${picking}`);
    return {
        box, picking,
        pick: () => { want(); setAsked(true); },
        write: () => {
            want();
            setAsked(false);
            store.dispatch({ type: 'forgotten', key: source });
        },
        change: async (taken: Promise<boolean>) => {
            want();
            if (await taken) setAsked(false);
            else want(false);
        },
        takeOver: (on: boolean) => {
            want();
            store.dispatch({ type: 'overridden', key: own, on });
        },
    };
}

type Origin = ReturnType<typeof useOrigin>;

/** The value typed here, or the ConfigMap to take it from instead. */
function Editable({ deployment, row, hint, origin }: {
    deployment: string; row: Extract<SettingRow, { is: 'value' }>; hint: string; origin: Origin;
}) {
    const { field } = row;
    const label = `${deployment} ${field}`;
    const { picking, pick, write, change, takeOver } = origin;
    const takes = canTake(viewOf(useDraft().state), row);
    return (
        <Row actions={<>
            {row.inCode && (
                <Action name={`Keep the value of ${label}`} onPress={() => takeOver(false)}>
                    Keep the one set in code
                </Action>
            )}
            {takes && (
                <Action name={picking ? `Write ${label} here` : `Take ${label} from a ConfigMap`}
                    onPress={picking ? write : pick}>
                    {picking ? 'Write it here' : 'Take from a ConfigMap'}
                </Action>
            )}
        </>}>
            {picking
                ? <Sources deployment={deployment} field={field}
                    onGive={taken => void change(taken)} />
                : <ValueField deployment={deployment} row={row} hint={hint} />}
        </Row>
    );
}

export function SettingField({ live, deployment, row }: {
    live: ManifestState; deployment: string; row: SettingRow;
}) {
    const { store, state } = useDraft();
    const { field } = row;
    const origin = useOrigin(deployment, row);
    const hint = settingHint(live, viewOf(state), deployment, field, state.overriding);
    const label = `${deployment} ${field}`;
    const instead = (onPress: () => void) => (
        <Action name={`Use a value for ${label}`} onPress={onPress}>Use a value instead</Action>
    );
    return (
        <div ref={origin.box}>
            {row.is === 'reference' && (
                <Row actions={row.value && instead(() =>
                    void origin.change(store.edit(replaceReference(deployment, field))))}>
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
