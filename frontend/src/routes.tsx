import { type RouteObject, useParams } from 'react-router';
import { Header } from './ui/Header';

function Overview() {
    return <Header current="Overview" />;
}

function History() {
    return (
        <>
            <Header current="History" />
            <main><h1>History</h1></main>
        </>
    );
}

function Workload() {
    // A splat, because the name of a workload may hold slashes.
    const name = useParams()['*'];
    return (
        <>
            <Header current="Overview" />
            <main><h1>{name}</h1></main>
        </>
    );
}

export const routes: RouteObject[] = [
    { path: '/', element: <Overview /> },
    { path: '/history', element: <History /> },
    { path: '/workloads/*', element: <Workload /> },
];
