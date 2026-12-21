import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ApiError } from "../api/client";
import { initTheme } from "../components/theme";
import "../styles.css";
import { AdminAuthProvider, useAdminAuth } from "./auth";
import { AdminLayout } from "./Layout";
import { Activity } from "./pages/Activity";
import { Credits } from "./pages/Credits";
import { LegalRequests } from "./pages/LegalRequests";
import { AdminLogin } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Plans } from "./pages/Plans";
import { Security } from "./pages/Security";
import { ShowroomDetail } from "./pages/ShowroomDetail";
import { Showrooms } from "./pages/Showrooms";
import { PlanRequests } from "./pages/PlanRequests";
import { Subscriptions } from "./pages/Subscriptions";

initTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    },
  },
});

function NotFound() {
  const { pathname } = useLocation();
  return (
    <div className="card notice">
      <h2>Page not found</h2>
      <p className="muted">There's nothing at {pathname}.</p>
    </div>
  );
}

function App() {
  const { loading, waiting } = useAdminAuth();
  if (loading) return <p className="muted center">{waiting ? "Can't reach QuickQuotation. Reconnecting…" : "Loading…"}</p>;
  return (
    <Routes>
      <Route path="/login" element={<AdminLogin />} />
      <Route element={<AdminLayout />}>
        <Route index element={<Overview />} />
        <Route path="showrooms" element={<Showrooms />} />
        <Route path="showrooms/:id" element={<ShowroomDetail />} />
        <Route path="subscriptions" element={<Subscriptions />} />
        <Route path="plan-requests" element={<PlanRequests />} />
        <Route path="credits" element={<Credits />} />
        <Route path="plans" element={<Plans />} />
        <Route path="legal-requests" element={<LegalRequests />} />
        <Route path="activity" element={<Activity />} />
        <Route path="security" element={<Security />} />
        <Route path="*" element={<NotFound />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

document.title = "QuickQuotation Platform Admin";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AdminAuthProvider>
          <App />
        </AdminAuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
