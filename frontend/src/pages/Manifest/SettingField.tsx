// One field of the configuration of a Deployment or a Job, wherever its value comes from.
import type { Kind } from '../../api/types';
import { Button } from '../../ui/Button';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { Select } from '../../ui/Select';
import { viewOf } from './draft';
import { replaceReference, takeFrom, valueEdits, type Workloads } from './edits';
import { canTake, keyOf, type SettingRow, sourcesOf, textOf } from './fields';
import { Action, ChoiceField, Row, TextField, useFocusOn } from './Parts';
import { useDraft } from './useDraft';

const BOOLEANS = [
    { value: '', label: 'Class default' }, { value: 'true', label: 'true' },
    { value: 'false', label: 'false' },
];

/** What the field does not say already by itself. */
const beyond = (hint: string) => (hint === 'Class default' ? '' : hint);

/** The Deployment or the Job a setting is of. */
interface Owner { section: Workloads; name: string }

const pathOf = ({ section, name }: Owner, field: string, part = 'config') =>
    [section, name, part, field];

/** What can be typed, or chosen when it is true or false. */
function ValueField({ owner, row, hint }: {
    owner: Owner; row: Extract<SettingRow, { is: 'value' }>; hint: string;
}) {
    const { field, kind, value } = row;
    const path = pathOf(owner, field);
    const build = (text: string) => valueEdits(path, kind, text);
    const common = {
        path, label: field, name: `${owner.name} ${field}`, value: textOf(value), hint, build,
    };
    if (kind === 'boolean' && (!value || ['true', 'false'].includes(textOf(value)))) {
        // What the select says already is not said again beside it.
        return <ChoiceField {...common} options={BOOLEANS}
            hint={beyond(hint)} />;
    }
    // Without a value, and nothing in the code either, it would look like one to fill in.
    const empty = value ? 'Empty' : row.inCode ? undefined : 'Class default';
    return <TextField {...common} hint={beyond(hint)} placeholder={empty} />;
}

/** What is done to where the value comes from; the control it brings gets the focus. */
function useOrigin(owner: Owner, row: SettingRow) {
    const { store, state } = useDraft();
    const { section, name } = owner;
    const own = pathOf(owner, row.field);
    const key = keyOf(pathOf(owner, row.field, 'configRefs'));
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
            const [map, from] = JSON.parse(value) as [string, string];
            fill(value, 'sent');
            const taken = store.edit(takeFrom(section, name, row.field, map, from),
                { key, value, again: 'Press Take this value to send it again' });
            if (!await bring('reference', taken)) fill(value);
        },
        close: () => { want(drawn('value')); fill(); forget(); },
        useValue: () => bring('value', store.edit(replaceReference(section, name, row.field))),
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
    // The first one until another is chosen: the menu holds only values that can be taken.
    const picked = chosen || (sources[0]?.value ?? '');
    return (
        <Row actions={<>
            <Button label={`Take this value for ${label}`} onClick={() => void take(picked)}
                // What was chosen may be gone from the ConfigMap by now.
                blocked={waiting || !sources.some(({ value }) => value === picked)}>
                Take this value
            </Button>
            <Action name={`Write ${label} here`} blocked={waiting} onPress={close}>
                Write it here
            </Action>
        </>}>
            <Select label={field} name={`ConfigMap for ${label}`} value={picked}
                options={sources}
                onChange={choose} disabled={waiting} error={error} />
        </Row>
    );
}

/** The value typed here, or the ConfigMap to take it from instead. */
function Editable({ owner, row, hint, origin }: {
    owner: Owner; row: Extract<SettingRow, { is: 'value' }>; hint: string; origin: Origin;
}) {
    const label = `${owner.name} ${row.field}`;
    const takes = canTake(viewOf(useDraft().state), row);
    if (origin.picking) return <Picker field={row.field} label={label} origin={origin} />;
    return (
        <Row beside={!row.inCode && !beyond(hint)} actions={<>
            {row.inCode && (
                <Action name={`Keep the value of ${label}`}
                    onPress={() => void origin.keep(row.kind)}>
                    Keep the one set in code
                </Action>
            )}
            {takes && (
                <Action name={`Use a ConfigMap for ${label}`} onPress={origin.open}>
                    Use a ConfigMap
                </Action>
            )}
        </>}>
            <ValueField owner={owner} row={row} hint={hint} />
        </Row>
    );
}

export function SettingField({ section, name, row, hint }: Owner & {
    row: SettingRow; hint: string;
}) {
    const { field } = row;
    const owner = { section, name };
    const origin = useOrigin(owner, row);
    const label = `${name} ${field}`;
    // The next run of a Job needs a value; a Deployment goes on with the one it has.
    const canLeave = row.is === 'reference' && (row.value !== undefined || section === 'jobs');
    const instead = (onPress: () => void) => (
        <Action name={`Use a value for ${label}`} onPress={onPress}>Use a value instead</Action>
    );
    return (
        <div ref={origin.box}>
            {row.is === 'reference' && (
                <Row actions={canLeave && instead(() => void origin.useValue())}>
                    <Field label={field} name={label} value={row.source} hint={hint} />
                </Row>
            )}
            {row.is === 'code' && (
                <Row actions={row.replaceable && instead(origin.takeOver)}>
                    <Fact label={field} hint={hint}>{row.text ?? 'Not shown'}</Fact>
                </Row>
            )}
            {row.is === 'value' && (
                <Editable owner={owner} row={row} hint={hint} origin={origin} />
            )}
        </div>
    );
}
