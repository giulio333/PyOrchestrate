// One field of the configuration of a Deployment, wherever its value comes from.
import type { Kind } from '../../api/types';
import { Button } from '../../ui/Button';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { replaceReference, takeFrom, valueEdits } from './edits';
import { canTake, keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';

const BOOLEANS = [
    { value: '', label: 'Class default' }, { value: 'true', label: 'true' },
    { value: 'false', label: 'false' },
];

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

/** What is done to where the value comes from; the control it brings gets the focus. */
function useOrigin(deployment: string, row: SettingRow) {
    const { store, state } = useDraft();
    const own = pathOf(deployment, row.field);
    const key = keyOf(pathOf(deployment, row.field, 'configRefs'));
    // Kept as what is written to add something, which it is until the button is pressed.
    // That it was sent is beside it: the answer may come after a visit to another page.
    const [chosen, sent] = state.adding[key] ?? [];
    const fill = (...values: string[]) => store.dispatch({ type: 'adding', key, values });
    const forget = () => store.dispatch({ type: 'forgotten', key });
    const picking = canTake(viewOf(state), row) && chosen !== undefined;
    const drawn = (is: SettingRow['is'], picks = false) => `${is} ${picks}`;
    const { box, want, unwant } = useFocusOn(drawn(row.is, picking));
    /** Once it is taken no picker is open, wherever the value comes from next. */
    const bring = async (is: SettingRow['is'], taken: Promise<boolean>) => {
        want(drawn(is));
        const done = await taken;
        if (done) fill();
        else unwant(drawn(is));
        return done;
    };
    const overridden = (on: boolean) =>
        store.dispatch({ type: 'overridden', key: keyOf(own), on });
    return {
        box, picking, chosen: chosen ?? '', waiting: sent !== undefined,
        error: state.refused[key]?.detail,
        open: () => { want(drawn('value', true)); fill(''); },
        choose: (next: string) => { fill(next); forget(); },
        take: async (value: string) => {
            const [map, name] = JSON.parse(value) as [string, string];
            fill(value, 'sent');
            const taken = store.edit(takeFrom(deployment, row.field, map, name),
                { key, value, again: 'Press Take this value to send it again' });
            if (!await bring('reference', taken)) fill(value);
        },
        close: () => { want(drawn('value')); fill(); forget(); },
        useValue: () => bring('value', store.edit(replaceReference(deployment, row.field))),
        keep: async (kind: Kind | null) => {
            // Leaving the field to press the button may have sent what is in it.
            if (await bring('code', store.edit(valueEdits(own, kind, '')))) overridden(false);
        },
        takeOver: () => { want(drawn('value')); overridden(true); },
    };
}

type Origin = ReturnType<typeof useOrigin>;

/** A form as those that add something: nothing is sent before its button is pressed. */
function Picker({ field, label, origin }: { field: string; label: string; origin: Origin }) {
    const { chosen, waiting, error, choose, take, close } = origin;
    const sources = sourcesOf(viewOf(useDraft().state)).map(({ map, key }) => (
        { value: JSON.stringify([map, key]), label: `${map}.${key}` }));
    return (
        <Row actions={<>
            <Button label={`Take this value for ${label}`} onClick={() => void take(chosen)}
                // What was chosen may be gone from the ConfigMap by now.
                blocked={waiting || !sources.some(({ value }) => value === chosen)}>
                Take this value
            </Button>
            <Action name={`Write ${label} here`} blocked={waiting} onPress={close}>
                Write it here
            </Action>
        </>}>
            <Select label={field} name={`ConfigMap for ${label}`} value={chosen}
                options={[{ value: '', label: 'Pick a value of a ConfigMap' }, ...sources]}
                onChange={choose} disabled={waiting} error={error} />
        </Row>
    );
}

/** The value typed here, or the ConfigMap to take it from instead. */
function Editable({ deployment, row, hint, origin }: {
    deployment: string; row: Extract<SettingRow, { is: 'value' }>; hint: string; origin: Origin;
}) {
    const label = `${deployment} ${row.field}`;
    const takes = canTake(viewOf(useDraft().state), row);
    if (origin.picking) return <Picker field={row.field} label={label} origin={origin} />;
    return (
        <Row actions={<>
            {row.inCode && (
                <Action name={`Keep the value of ${label}`}
                    onPress={() => void origin.keep(row.kind)}>
                    Keep the one set in code
                </Action>
            )}
            {takes && (
                <Action name={`Take ${label} from a ConfigMap`} onPress={origin.open}>
                    Take from a ConfigMap
                </Action>
            )}
        </>}>
            <ValueField deployment={deployment} row={row} hint={hint} />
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
