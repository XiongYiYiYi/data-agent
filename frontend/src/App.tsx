import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Route, Routes } from "react-router";

import { CaseListPage, CasePage } from "./features/auth/CasePage";
import { LoginPage } from "./features/auth/LoginPage";
import { VerifyPage } from "./features/verify/VerifyPage";

const WorkbenchApp = lazy(() => import("./features/workbench/WorkbenchApp"));
const MetricsPage = lazy(() => import("./features/metrics/MetricsPage"));
const EvalsPage = lazy(() => import("./features/evals/EvalsPage"));
const RunsPage = lazy(() => import("./features/runs/RunsPage"));
const ImproveCenter = lazy(() => import("./features/improve/ImproveApp"));
const PrototypeApp = lazy(() => import("./features/prototype/PrototypeApp"));
const ActionsApp = lazy(() => import("./features/prototype/actions/ActionsApp"));
const ImproveApp = lazy(() => import("./features/prototype/improve/ImproveApp"));
const AttributionApp = lazy(() => import("./features/prototype/attribution/AttributionApp"));

const queryClient = new QueryClient();

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<VerifyPage />} />
          <Route
            element={
              <Suspense fallback={null}>
                <WorkbenchApp
                  renderPage={(page, identity) => (
                    <Suspense fallback={null}>
                      {page === "evals" ? <EvalsPage key={identity.id} identityId={identity.id} /> : page === "metrics" ? <MetricsPage regionOnly={identity.scope !== "all"} /> : page === "improve" ? <ImproveCenter key={identity.id} identity={identity} /> : <RunsPage key={identity.id} identity={identity} />}
                    </Suspense>
                  )}
                />
              </Suspense>
            }
          >
            <Route path="/ask/:threadId?" />
            <Route path="/anomalies/:eventId?" />
            <Route path="/tasks/:taskId?" />
            <Route path="/clock" />
            <Route path="/metrics" />
            <Route path="/evals" />
            <Route path="/runs/:runId?" />
            <Route path="/improve/cases/:caseId" />
            <Route path="/improve/drafts/:draftId?" />
            <Route path="/improve/releases/:releaseId?" />
            <Route path="/improve/history" />
            <Route path="/improve" />
          </Route>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/cases" element={<CaseListPage />} />
          <Route path="/cases/:caseId" element={<CasePage />} />
          <Route
            path="/prototype/actions/*"
            element={
              <Suspense fallback={null}>
                <ActionsApp />
              </Suspense>
            }
          />
          <Route
            path="/prototype/improve/*"
            element={
              <Suspense fallback={null}>
                <ImproveApp />
              </Suspense>
            }
          />
          <Route
            path="/prototype/attribution/*"
            element={
              <Suspense fallback={null}>
                <AttributionApp />
              </Suspense>
            }
          />
          <Route
            path="/prototype/*"
            element={
              <Suspense fallback={null}>
                <PrototypeApp />
              </Suspense>
            }
          />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
