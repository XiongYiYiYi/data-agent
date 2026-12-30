import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router";

import { VerifyPage } from "./features/verify/VerifyPage";

const queryClient = new QueryClient();

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<VerifyPage />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
