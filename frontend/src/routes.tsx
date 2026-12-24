import { type RouteObject } from 'react-router';
import { History } from './pages/History';
import { Manifest } from './pages/Manifest';
import { Overview } from './pages/Overview';
import { Shell } from './pages/Shell';
import { Workload } from './pages/Workload';

export const routes: RouteObject[] = [{
    element: <Shell />,
    children: [
        { path: '/', element: <Overview /> },
        { path: '/history', element: <History /> },
        { path: '/manifest', element: <Manifest /> },
        { path: '/workloads/*', element: <Workload /> },
    ],
}];
