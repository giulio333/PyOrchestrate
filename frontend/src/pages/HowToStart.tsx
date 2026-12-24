import { Link } from 'react-router';
import styles from './Overview.module.css';

/** What to do where there is no workload yet, and so no agent class. */
export function HowToStart() {
    return (
        <p className={styles.hint}>
            One appears when the orchestrator is given a Deployment or a Job, from your
            code or from a file written in <Link to="/manifest">Manifest</Link>.
        </p>
    );
}
