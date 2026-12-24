// The whole configuration as the text it is.
import { useId } from 'react';
import { naming, Problem } from '../../ui/Labelled';
import styles from './Manifest.module.css';
import { yamlOf } from './draft';
import { useDraft } from './useDraft';

export function Yaml() {
    const { store, state } = useDraft();
    const id = useId();
    const yaml = yamlOf(state);
    const error = state.draft?.error ?? undefined;
    return (
        <div>
            <textarea {...naming(id, { name: 'Manifest as YAML', error })} className={styles.yaml}
                value={yaml} wrap="off" rows={yaml.split('\n').length} spellCheck={false}
                autoComplete="off" autoCapitalize="off"
                readOnly={state.busy !== null || state.pending > 0}
                onChange={event => store.type(event.target.value)} />
            {/* The line under the title says it too, unless it says that all is read only. */}
            {error && <Problem id={id} quiet={state.live?.can_apply}>{error}</Problem>}
        </div>
    );
}
