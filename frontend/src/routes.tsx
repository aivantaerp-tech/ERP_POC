import { lazy, Suspense } from 'react';
import type { ReactNode } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { Result, Spin } from 'antd';
import { RequireAuth } from './auth/RequireAuth';
import { RequirePrivilege } from './auth/RequirePrivilege';
import { P } from './auth/privileges';
import { AppLayout } from './layout/AppLayout';
import { LoginPage } from './pages/LoginPage';
import { ChangePasswordPage } from './pages/ChangePasswordPage';
import { HomePage } from './pages/HomePage';

const UsersPage = lazy(() => import('./pages/admin/UsersPage'));
const RolesPage = lazy(() => import('./pages/admin/RolesPage'));
const AuditPage = lazy(() => import('./pages/admin/AuditPage'));
const ApiHubPage = lazy(() => import('./pages/apihub/ApiHubPage'));
const OrgsPage = lazy(() => import('./pages/admin/OrgsPage'));
const DffDesignerPage = lazy(() => import('./pages/flex/DffDesignerPage'));
const KffPage = lazy(() => import('./pages/flex/KffPage'));
const JournalsPage = lazy(() => import('./pages/gl/JournalsPage'));
const JournalEditPage = lazy(() => import('./pages/gl/JournalEditPage'));
const TrialBalancePage = lazy(() => import('./pages/gl/TrialBalancePage'));
const PeriodsPage = lazy(() => import('./pages/gl/PeriodsPage'));
const InboxPage = lazy(() => import('./pages/workflow/InboxPage'));
const InstancePage = lazy(() => import('./pages/workflow/InstancePage'));
const ImportsPage = lazy(() => import('./pages/imports/ImportsPage'));
const NotificationsPage = lazy(() => import('./pages/notifications/NotificationsPage'));

function Guard({ code, children }: { code: string | string[]; children: ReactNode }) {
  return (
    <RequirePrivilege code={code} page>
      <Suspense fallback={<Spin style={{ display: 'block', marginTop: 64 }} />}>{children}</Suspense>
    </RequirePrivilege>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        path="/change-password"
        element={
          <RequireAuth>
            <ChangePasswordPage />
          </RequireAuth>
        }
      />
      <Route
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        <Route index element={<HomePage />} />
        <Route path="admin/users" element={<Guard code={P.USER_MANAGE}><UsersPage /></Guard>} />
        <Route path="admin/roles" element={<Guard code={P.ROLE_MANAGE}><RolesPage /></Guard>} />
        <Route path="admin/audit" element={<Guard code={P.AUDIT_VIEW}><AuditPage /></Guard>} />
        <Route path="admin/api-hub" element={<Guard code={P.API_CLIENT_MANAGE}><ApiHubPage /></Guard>} />
        <Route path="setup/orgs" element={<Guard code={P.ORG_MANAGE}><OrgsPage /></Guard>} />
        <Route path="flex/dff" element={<Guard code={P.FLEX_MANAGE}><DffDesignerPage /></Guard>} />
        <Route path="flex/kff" element={<Guard code={[P.FLEX_MANAGE, P.COA_MANAGE]}><KffPage /></Guard>} />
        <Route path="gl/journals" element={<Guard code={[P.JOURNAL_VIEW, P.JOURNAL_CREATE]}><JournalsPage /></Guard>} />
        <Route path="gl/journals/new" element={<Guard code={P.JOURNAL_CREATE}><JournalEditPage /></Guard>} />
        <Route path="gl/journals/:id" element={<Guard code={[P.JOURNAL_VIEW, P.JOURNAL_CREATE]}><JournalEditPage /></Guard>} />
        <Route path="gl/trial-balance" element={<Guard code={P.JOURNAL_VIEW}><TrialBalancePage /></Guard>} />
        <Route path="gl/periods" element={<Guard code={P.PERIOD_MANAGE}><PeriodsPage /></Guard>} />
        <Route path="workflow/inbox" element={<Guard code={P.WF_TASK_ACT}><InboxPage /></Guard>} />
        <Route path="workflow/instances/:id" element={<Guard code={P.WF_TASK_ACT}><InstancePage /></Guard>} />
        <Route path="imports" element={<Guard code={P.IMP_RUN}><ImportsPage /></Guard>} />
        <Route path="notifications" element={<Suspense fallback={<Spin />}><NotificationsPage /></Suspense>} />
        <Route path="*" element={<Result status="404" title="Page not found" />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
