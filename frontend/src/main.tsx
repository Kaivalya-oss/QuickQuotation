import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ApiError } from "./api/client";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { Dashboard } from "./pages/Dashboard";
import { Login } from "./pages/Login";
import { SelectShowroom } from "./pages/SelectShowroom";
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

function NotBuiltYet() {
  const { pathname } = useLocation();
  return (
    <div className="card notice">
      <h2>Coming soon</h2>
      <p className="muted">The {pathname.slice(1).replace("-", " ")} screens are part of a later step.</p>
    </div>
  );
}

function App() {
  const { loading } = useAuth();
  if (loading) return <p className="muted center">Loading…</p>;
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/select-showroom" element={<SelectShowroom />} />
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="*" element={<NotBuiltYet />} />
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
