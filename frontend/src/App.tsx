import { App as AntApp, ConfigProvider } from 'antd';
import enUS from 'antd/locale/en_US';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { isApiError } from './api/client';
import { AuthProvider } from './auth/AuthContext';
import { DirectionProvider, useDirection } from './layout/DirectionContext';
import { AppRoutes } from './routes';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, err) => count < 2 && !(isApiError(err) && err.status >= 400 && err.status < 500),
      refetchOnWindowFocus: false,
    },
  },
});

function Themed() {
  const { direction } = useDirection();
  // Arabic (ar_EG) locale can be selected here alongside direction="rtl" in phase 1.
  return (
    <ConfigProvider direction={direction} locale={enUS} theme={{ token: { colorPrimary: '#1f5fa8' } }}>
      <AntApp>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </AntApp>
    </ConfigProvider>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <DirectionProvider>
          <Themed />
        </DirectionProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
