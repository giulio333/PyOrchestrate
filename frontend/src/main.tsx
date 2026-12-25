import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, RouterProvider } from 'react-router';
import { watchKeys } from './pages/focus';
import { routes } from './routes';
import { startFavicon } from './ui/favicon';
import { startTheme } from './ui/theme';
import './styles/tokens.css';
import './styles/base.css';

const root = document.getElementById('root');
if (root === null) throw new Error('index.html has no #root');
startTheme();
startFavicon();
watchKeys();
const client = new QueryClient();
createRoot(root).render(
    <QueryClientProvider client={client}>
        <RouterProvider router={createBrowserRouter(routes)} />
    </QueryClientProvider>,
);
