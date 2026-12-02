import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import { AppLayout } from './layouts/AppLayout';
import { PageLoadingFallback } from './components/PageLoadingFallback';

function lazyPage<T extends Record<string, React.ComponentType<any>>>(
  loader: () => Promise<T>,
  exportName: keyof T
) {
  return lazy(() => loader().then((module) => ({ default: module[exportName] })));
}

const AuthPage = lazyPage(() => import('./pages/AuthPage'), 'AuthPage');
const DashboardPage = lazyPage(() => import('./pages/DashboardPage'), 'DashboardPage');
const NewAuditPage = lazyPage(() => import('./pages/NewAuditPage'), 'NewAuditPage');
const InvestigationPage = lazyPage(() => import('./pages/InvestigationPage'), 'InvestigationPage');
const AuditResultsPage = lazyPage(() => import('./pages/AuditResultsPage'), 'AuditResultsPage');
const AuditHistoryPage = lazyPage(() => import('./pages/AuditHistoryPage'), 'AuditHistoryPage');
const SettingsPage = lazyPage(() => import('./pages/SettingsPage'), 'SettingsPage');
const ModelPerformancePage = lazyPage(() => import('./pages/ModelPerformancePage'), 'ModelPerformancePage');
const InvestigationsPage = lazyPage(() => import('./pages/InvestigationsPage'), 'InvestigationsPage');
const InvestigationWorkspacePage = lazyPage(
  () => import('./pages/InvestigationWorkspacePage'),
  'InvestigationWorkspacePage'
);
const VersionComparePage = lazyPage(() => import('./pages/VersionComparePage'), 'VersionComparePage');
const AdminPage = lazyPage(() => import('./pages/AdminPage'), 'AdminPage');
const IntegrityPage = lazyPage(() => import('./pages/IntegrityPage'), 'IntegrityPage');
const MonitoringPage = lazyPage(() => import('./pages/MonitoringPage'), 'MonitoringPage');
const DomainIntelligencePage = lazyPage(
  () => import('./pages/DomainIntelligencePage'),
  'DomainIntelligencePage'
);
const KnowledgeGraphPage = lazyPage(() => import('./pages/KnowledgeGraphPage'), 'KnowledgeGraphPage');
const BenchmarkLabPage = lazyPage(() => import('./pages/BenchmarkLabPage'), 'BenchmarkLabPage');
const OrchestratorPage = lazyPage(() => import('./pages/OrchestratorPage'), 'OrchestratorPage');
const OrchestratorDashboardPage = lazyPage(
  () => import('./pages/OrchestratorDashboardPage'),
  'OrchestratorDashboardPage'
);
const EvaluationLabPage = lazyPage(() => import('./pages/EvaluationLabPage'), 'EvaluationLabPage');
const CostPerformancePage = lazyPage(() => import('./pages/CostPerformancePage'), 'CostPerformancePage');
const RedTeamPage = lazyPage(() => import('./pages/RedTeamPage'), 'RedTeamPage');
const ExecutivePage = lazyPage(() => import('./pages/ExecutivePage'), 'ExecutivePage');
const LaunchReadinessPage = lazyPage(() => import('./pages/LaunchReadinessPage'), 'LaunchReadinessPage');

const AppRoutes: React.FC = () => {
  const { user, loading } = useAuth();

  if (loading) {
    return <PageLoadingFallback fullScreen label="Loading TrustChain AI..." />;
  }

  if (!user) {
    return (
      <Suspense fallback={<PageLoadingFallback fullScreen label="Loading sign-in..." />}>
        <AuthPage />
      </Suspense>
    );
  }

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/new-audit" element={<NewAuditPage />} />
        <Route path="/investigations" element={<InvestigationsPage />} />
        <Route path="/investigations/:investigationId" element={<InvestigationWorkspacePage />} />
        <Route path="/investigation-orchestrator" element={<OrchestratorPage />} />
        <Route path="/orchestrator-dashboard" element={<OrchestratorDashboardPage />} />
        <Route path="/domain-intelligence" element={<DomainIntelligencePage />} />
        <Route path="/knowledge-graph" element={<KnowledgeGraphPage />} />
        <Route path="/benchmarks" element={<BenchmarkLabPage />} />
        <Route path="/evaluation-lab" element={<EvaluationLabPage />} />
        <Route path="/cost-performance" element={<CostPerformancePage />} />
        <Route path="/red-team" element={<RedTeamPage />} />
        <Route path="/executive" element={<ExecutivePage />} />
        <Route path="/compare" element={<VersionComparePage />} />
        <Route path="/audits/:auditId/investigate" element={<InvestigationPage />} />
        <Route path="/audits/:auditId/results" element={<AuditResultsPage />} />
        <Route path="/history" element={<AuditHistoryPage />} />
        <Route path="/self-audit" element={<ModelPerformancePage />} />
        <Route path="/integrity" element={<IntegrityPage />} />
        <Route path="/monitoring" element={<MonitoringPage />} />
        <Route path="/admin" element={<AdminPage />} />
        <Route path="/launch-readiness" element={<LaunchReadinessPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
};

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  );
};

export default App;
