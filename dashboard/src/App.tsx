import { useCallback, useMemo, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { ConfigRequiredScreen } from './components/ConfigRequiredScreen';
import { LoginScreen } from './components/LoginScreen';
import { ToastProvider } from './components/ToastProvider';
import { UnauthorizedScreen } from './components/UnauthorizedScreen';
import { useAdminAuth } from './hooks/useAuth';
import { getEnvConfigStatus, getSupabaseClient } from './lib/supabase';
import { DraftDetailPage } from './pages/DraftDetailPage';
import { InboxPage } from './pages/InboxPage';
import { LogsPage } from './pages/LogsPage';
import { OverviewPage } from './pages/OverviewPage';
import { SettingsPage } from './pages/SettingsPage';
import { SourcesPage } from './pages/SourcesPage';

interface AuthenticatedAppProps {
  client: SupabaseClient;
}

export function AuthenticatedDashboard({ client }: AuthenticatedAppProps) {
  const { authState, recheckSession, signOut } = useAdminAuth(client);
  const [brandName, setBrandName] = useState('Economic Wire AI');
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);

  const handleDataLoaded = useCallback(() => {
    setLastUpdatedAt(new Date());
  }, []);

  if (authState.status === 'loading') {
    return (
      <main
        style={{
          minHeight: '100dvh',
          display: 'grid',
          placeItems: 'center',
          padding: 20,
        }}
      >
        <div className="stack" style={{ alignItems: 'center' }}>
          <div className="brand-mark">EW</div>
          <div style={{ color: 'var(--text-secondary)' }}>Đang xác thực phiên quản trị...</div>
        </div>
      </main>
    );
  }

  if (authState.status === 'unauthenticated') {
    return (
      <LoginScreen
        client={client}
        brandName={brandName}
        initialError={authState.error ?? null}
      />
    );
  }

  if (authState.status === 'unauthorized') {
    return (
      <UnauthorizedScreen
        email={authState.user.email}
        errorDetail={authState.errorDetail}
        onRetry={() => void recheckSession()}
        onSignOut={() => void signOut()}
      />
    );
  }

  const userId = authState.user.id;
  const adminEmail = authState.admin.email || authState.user.email || null;

  return (
    <Routes>
      <Route
        element={
          <AppShell
            brandName={brandName}
            adminEmail={adminEmail}
            lastUpdatedAt={lastUpdatedAt}
            onSignOut={() => void signOut()}
          />
        }
      >
        <Route
          path="/"
          element={<OverviewPage client={client} onDataLoaded={handleDataLoaded} />}
        />
        <Route
          path="/inbox"
          element={<InboxPage client={client} onDataLoaded={handleDataLoaded} />}
        />
        <Route
          path="/drafts/:id"
          element={
            <DraftDetailPage
              client={client}
              userId={userId}
              onDataLoaded={handleDataLoaded}
            />
          }
        />
        <Route
          path="/sources"
          element={
            <SourcesPage
              client={client}
              userId={userId}
              onDataLoaded={handleDataLoaded}
            />
          }
        />
        <Route
          path="/settings"
          element={
            <SettingsPage
              client={client}
              userId={userId}
              onBrandNameUpdate={setBrandName}
              onDataLoaded={handleDataLoaded}
            />
          }
        />
        <Route
          path="/logs"
          element={
            <LogsPage
              client={client}
              userId={userId}
              onDataLoaded={handleDataLoaded}
            />
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export function App({ injectedClient }: { injectedClient?: SupabaseClient | null }) {
  const envStatus = useMemo(() => getEnvConfigStatus(), []);
  const client = injectedClient !== undefined ? injectedClient : getSupabaseClient();

  return (
    <ToastProvider>
      <HashRouter>
        {!client ? (
          <ConfigRequiredScreen envStatus={envStatus} />
        ) : (
          <AuthenticatedDashboard client={client} />
        )}
      </HashRouter>
    </ToastProvider>
  );
}

export default App;
