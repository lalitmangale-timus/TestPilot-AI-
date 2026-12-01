import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Loading, ToastProvider } from "./components/ui";
import "./index.css";
import AppLayout from "./layouts/AppLayout";
import { AppProvider, useApp } from "./lib/app-state";
import Login from "./pages/Login";

const Overview = lazy(() => import("./pages/Overview"));
const NewAssessment = lazy(() => import("./pages/NewAssessment"));
const Projects = lazy(() => import("./pages/Projects"));
const Discovery = lazy(() => import("./pages/Discovery"));
const TestPlans = lazy(() => import("./pages/TestPlans"));
const TestCases = lazy(() => import("./pages/TestCases"));
const LiveExecution = lazy(() => import("./pages/LiveExecution"));
const Functional = lazy(() => import("./pages/Functional"));
const Responsive = lazy(() => import("./pages/Responsive"));
const Visual = lazy(() => import("./pages/Visual"));
const AccessibilityPage = lazy(() => import("./pages/AccessibilityPage"));
const PerformancePage = lazy(() => import("./pages/PerformancePage"));
const Defects = lazy(() => import("./pages/Defects"));
const Agents = lazy(() => import("./pages/Agents"));
const Regression = lazy(() => import("./pages/Regression"));
const History = lazy(() => import("./pages/History"));
const Reports = lazy(() => import("./pages/Reports"));
const Integrations = lazy(() => import("./pages/Integrations"));
const Users = lazy(() => import("./pages/Users"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const Onboarding = lazy(() => import("./pages/Onboarding"));
const Results = lazy(() => import("./pages/Results"));

/** Redirect an old bookmark to its new route, keeping the query string (e.g. ?run=12). */
function Alias({ to }: { to: string }) {
  const { search } = useLocation();
  return <Navigate to={to + search} replace />;
}

function Root() {
  const { me, loading } = useApp();
  if (loading) return <div className="p-8"><Loading label="Starting TestPilot" /></div>;
  if (!me) return <Login />;
  return (
    <Suspense fallback={<div className="p-8"><Loading /></div>}>
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<Overview />} />
          <Route path="onboarding" element={<Onboarding />} />
          <Route path="scan/new" element={<NewAssessment />} />
          <Route path="assessments/new" element={<Alias to="/scan/new" />} />
          <Route path="results" element={<Results />} />
          <Route path="issues" element={<Defects />} />
          <Route path="projects" element={<Projects />} />
          <Route path="discovery" element={<Discovery />} />
          <Route path="plans" element={<TestPlans />} />
          <Route path="cases" element={<TestCases />} />
          <Route path="live" element={<LiveExecution />} />
          <Route path="functional" element={<Functional />} />
          <Route path="responsive" element={<Responsive />} />
          <Route path="visual" element={<Visual />} />
          <Route path="accessibility" element={<AccessibilityPage />} />
          <Route path="performance" element={<PerformancePage />} />
          <Route path="defects" element={<Alias to="/issues" />} />
          <Route path="agents" element={<Agents />} />
          <Route path="regression" element={<Regression />} />
          <Route path="history" element={<History />} />
          <Route path="reports" element={<Reports />} />
          <Route path="integrations" element={<Integrations />} />
          <Route path="users" element={<Users />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AppProvider>
        <ToastProvider>
          <Root />
        </ToastProvider>
      </AppProvider>
    </BrowserRouter>
  </StrictMode>,
);
