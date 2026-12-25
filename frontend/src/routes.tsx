import { type RouteObject } from 'react-router';
import { Agents } from './pages/Agents';
import { History } from './pages/History';
import { Logs } from './pages/Logs';
import { Manifest } from './pages/Manifest';
import { MapPage } from './pages/Map';
import { Overview } from './pages/Overview';
import { Shell } from './pages/Shell';
import { Workload } from './pages/Workload';

export const routes: RouteObject[] = [{
    element: <Shell />,
    children: [
        { path: '/', element: <Overview /> },
        { path: '/map', element: <MapPage /> },
        { path: '/agents/*', element: <Agents /> },
        { path: '/history', element: <History /> },
        { path: '/logs', element: <Logs /> },
        { path: '/manifest', element: <Manifest /> },
        { path: '/workloads/*', element: <Workload /> },
    ],
}];
