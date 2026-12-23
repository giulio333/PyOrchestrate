import { type RouteObject, useParams } from 'react-router';
import { Overview } from './pages/Overview';
import { Shell } from './pages/Shell';

function History() {
    return <main><h1 tabIndex={-1}>History</h1></main>;
}

function Workload() {
    // A splat, because the name of a workload may hold slashes.
    const name = useParams()['*'];
    return <main><h1 tabIndex={-1}>{name}</h1></main>;
}

export const routes: RouteObject[] = [{
    element: <Shell />,
    children: [
        { path: '/', element: <Overview /> },
        { path: '/history', element: <History /> },
        { path: '/workloads/*', element: <Workload /> },
    ],
}];
