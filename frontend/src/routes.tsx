import { type RouteObject } from 'react-router';
import { History } from './pages/History';
import { Overview } from './pages/Overview';
import { Shell } from './pages/Shell';
import { Workload } from './pages/Workload';

export const routes: RouteObject[] = [{
    element: <Shell />,
    children: [
        { path: '/', element: <Overview /> },
        { path: '/history', element: <History /> },
        { path: '/workloads/*', element: <Workload /> },
    ],
}];
