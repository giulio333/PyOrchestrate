import { type RouteObject } from 'react-router';
import { Overview } from './pages/Overview';
import { Shell } from './pages/Shell';
import { Workload } from './pages/Workload';

function History() {
    return <main><h1 tabIndex={-1}>History</h1></main>;
}

export const routes: RouteObject[] = [{
    element: <Shell />,
    children: [
        { path: '/', element: <Overview /> },
        { path: '/history', element: <History /> },
        { path: '/workloads/*', element: <Workload /> },
    ],
}];
