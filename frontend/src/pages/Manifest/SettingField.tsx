// One field of the configuration of a Deployment, wherever its value comes from.
import { useState } from 'react';
import type { Kind, Setting } from '../../api/types';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { replaceReference, takeFrom, valueEdits, writeHere } from './edits';
import { canTake, keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';
import { useKept } from './useSent';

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

/** `onGive` is told of each choice sent, which resolves to whether it was taken. */
function Sources({ deployment, field, onGive, onBack }: {
    deployment: string; field: string;
    onGive: (taken: Promise<boolean>) => void; onBack: () => void;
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
            onChange={chosen => (chosen ? onGive(give(chosen)) : onBack())}
            onLeave={() => {
                const taken = leave();
                if (taken) onGive(taken);
            }}
            error={error} />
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
    const drawn = (is: SettingRow['is'], picks = false) => `${is} ${picks}`;
    const { box, want, unwant } = useFocusOn(drawn(row.is, picking));
    /** Once it is taken no choice is open, wherever the value comes from next. */
    const bring = async (is: SettingRow['is'], taken: Promise<boolean>) => {
        want(drawn(is));
        const done = await taken;
        if (done) setAsked(false);
        else unwant(drawn(is));
        return done;
    };
    const forget = () => store.dispatch({ type: 'forgotten', key: source });
    return {
        box, picking,
        pick: () => { want(drawn('value', true)); setAsked(true); },
        // Nothing was taken, so there is nothing to send, whatever is on its way.
        back: () => { setAsked(true); forget(); },
        choose: (taken: Promise<boolean>) => bring('reference', taken),
        useValue: () => bring('value', store.edit(replaceReference(deployment, row.field))),
        // Leaving a control to press one of these two may have sent what is in it.
        write: async (value?: Setting) => {
            if (await bring('value', store.edit(writeHere(deployment, row.field, value)))) forget();
        },
        keep: async (kind: Kind | null) => {
            const path = pathOf(deployment, row.field);
            if (await bring('code', store.edit(valueEdits(path, kind, '')))) {
                store.dispatch({ type: 'overridden', key: own, on: false });
            }
        },
        takeOver: () => {
            want(drawn('value'));
            store.dispatch({ type: 'overridden', key: own, on: true });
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
    const { picking, pick, back, choose, write, keep } = origin;
    const takes = canTake(viewOf(useDraft().state), row);
    return (
        <Row actions={<>
            {row.inCode && (
                <Action name={`Keep the value of ${label}`} onPress={() => void keep(row.kind)}>
                    Keep the one set in code
                </Action>
            )}
            {takes && (
                <Action name={picking ? `Write ${label} here` : `Take ${label} from a ConfigMap`}
                    onPress={picking ? () => void write(row.value) : pick}>
                    {picking ? 'Write it here' : 'Take from a ConfigMap'}
                </Action>
            )}
        </>}>
            {picking
                ? <Sources deployment={deployment} field={field}
                    onGive={taken => void choose(taken)} onBack={back} />
                : <ValueField deployment={deployment} row={row} hint={hint} />}
        </Row>
    );
}

export function SettingField({ deployment, row, hint }: {
    deployment: string; row: SettingRow; hint: string;
}) {
    const { field } = row;
    const origin = useOrigin(deployment, row);
    const label = `${deployment} ${field}`;
    const instead = (onPress: () => void) => (
        <Action name={`Use a value for ${label}`} onPress={onPress}>Use a value instead</Action>
    );
    return (
        <div ref={origin.box}>
            {row.is === 'reference' && (
                <Row actions={row.value && instead(() => void origin.useValue())}>
                    <Field label={field} name={label} value={row.source} hint={hint} />
                </Row>
            )}
            {row.is === 'code' && (
                <Row actions={row.replaceable && instead(origin.takeOver)}>
                    <Fact label={field} hint={hint}>{row.text ?? 'Not shown'}</Fact>
                </Row>
            )}
            {row.is === 'value' && (
                <Editable deployment={deployment} row={row} hint={hint} origin={origin} />
            )}
        </div>
    );
}
