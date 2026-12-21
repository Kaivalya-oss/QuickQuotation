import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ApiError } from "./api/client";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { RequireRole } from "./components/guards";
import { Layout } from "./components/Layout";
import { Credits } from "./pages/Credits";
import { Customers } from "./pages/Customers";
import { StopReminders } from "./pages/StopReminders";
import { Dashboard } from "./pages/Dashboard";
import { AcceptInvitation } from "./pages/AcceptInvitation";
import { FollowUpDetail, FollowUps } from "./pages/FollowUps";
import { ForgotPassword, ResetPassword } from "./pages/ForgotPassword";
import { Insights } from "./pages/Insights";
import { LeadDetail, Leads } from "./pages/Leads";
import { Login } from "./pages/Login";
import { Notifications } from "./pages/Notifications";
import { Plans } from "./pages/Plans";
import { QuotationDetail } from "./pages/QuotationDetail";
import { QuotationNew, Quotations } from "./pages/Quotations";
import { Reports } from "./pages/Reports";
import { SelectShowroom } from "./pages/SelectShowroom";
import { Settings } from "./pages/Settings";
import { Team } from "./pages/Team";
import { TestRideDetail, TestRides } from "./pages/TestRides";
import { Vehicles } from "./pages/Vehicles";
import { initTheme } from "./components/theme";
import "./styles.css";

initTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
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
  const { loading, waiting } = useAuth();
  if (loading) return <p className="muted center">{waiting ? "Can't reach QuickQuotation. Reconnecting…" : "Loading…"}</p>;
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/select-showroom" element={<SelectShowroom />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/showroom/invite" element={<AcceptInvitation />} />
      <Route path="/stop-reminders/:tenant/:token" element={<StopReminders />} />
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="quotations" element={<Quotations />} />
        <Route path="quotations/new" element={<QuotationNew />} />
        <Route path="quotations/:id" element={<QuotationDetail />} />
        <Route path="customers" element={<Customers />} />
        <Route path="leads" element={<Leads />} />
        <Route path="leads/:id" element={<LeadDetail />} />
        <Route path="follow-ups" element={<FollowUps />} />
        <Route path="follow-ups/:id" element={<FollowUpDetail />} />
        <Route path="test-rides" element={<TestRides />} />
        <Route path="test-rides/:id" element={<TestRideDetail />} />
        <Route path="vehicles" element={<Vehicles />} />
        <Route path="reports" element={<Reports />} />
        <Route path="insights" element={<Insights />} />
        <Route path="plans" element={<RequireRole roles={["OWNER"]}><Plans /></RequireRole>} />
        <Route path="credits" element={<RequireRole roles={["OWNER", "HEAD_OF_SALES"]}><Credits /></RequireRole>} />
        <Route path="team" element={<RequireRole roles={["OWNER", "HEAD_OF_SALES"]}><Team /></RequireRole>} />
        <Route path="settings" element={<RequireRole roles={["OWNER", "HEAD_OF_SALES"]}><Settings /></RequireRole>} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="*" element={<NotFound />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
