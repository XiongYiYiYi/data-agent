import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Route, Routes } from "react-router";

import { LoginPage } from "./features/auth/LoginPage";
import { VerifyPage } from "./features/verify/VerifyPage";

const WorkbenchApp = lazy(() => import("./features/workbench/WorkbenchApp"));
const MetricsPage = lazy(() => import("./features/metrics/MetricsPage"));
const PrototypeApp = lazy(() => import("./features/prototype/PrototypeApp"));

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
                  renderMetrics={(regionOnly) => (
                    <Suspense fallback={null}>
                      <MetricsPage regionOnly={regionOnly} />
                    </Suspense>
                  )}
                />
              </Suspense>
            }
          >
            <Route path="/ask/:threadId?" />
            <Route path="/metrics" />
          </Route>
          <Route path="/login" element={<LoginPage />} />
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
