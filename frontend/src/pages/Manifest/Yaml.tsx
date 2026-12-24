// The whole configuration as the text it is.
import styles from './Manifest.module.css';
import { yamlOf } from './draft';
import { useDraft } from './useDraft';

export function Yaml() {
    const { store, state } = useDraft();
    const yaml = yamlOf(state);
    return (
        <textarea className={styles.yaml} aria-label="Manifest as YAML" value={yaml} wrap="off"
            rows={yaml.split('\n').length} spellCheck={false} autoComplete="off"
            autoCapitalize="off" readOnly={state.busy !== null || state.pending > 0}
            aria-invalid={state.draft?.error ? true : undefined}
            onChange={event => store.type(event.target.value)} />
    );
}
