import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, clearTokens, hasRefreshToken, resumeSession, setSignedOutHandler, storeTokens, type Tokens } from "../api/client";

export type Role = "OWNER" | "HEAD_OF_SALES" | "SALESPERSON";

export interface ActiveTenant {
  tenant_id: string;
  name: string;
  role: Role;
  membership_id: string;
  status: string;
}

export interface Session {
  user: { id: string; email: string; full_name: string | null };
  active_tenant: ActiveTenant | null;
  tenants: { tenant_id: string; name: string; role: Role }[];
}

interface AuthState {
  session: Session | null;
  loading: boolean;
  /** Still loading because the server can't be reached. */
  waiting: boolean;
  signIn: (email: string, password: string) => Promise<Session>;
  selectShowroom: (tenantId: string) => Promise<void>;
  /** Starts the session an accepted invitation returned. */
  adoptSession: (data: Session & Tokens) => Session;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

function sessionOf(data: Session & Tokens): Session {
  return { user: data.user, active_tenant: data.active_tenant, tenants: data.tenants };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [waiting, setWaiting] = useState(false);
  const queryClient = useQueryClient();
  // Cached data belongs to one person in one showroom: drop all of it whenever who or where changes, so the
  // next person signing in on this browser never sees the previous person's data, even briefly.
  const forget = useCallback(() => queryClient.clear(), [queryClient]);

  useEffect(() => {
    setSignedOutHandler(() => { forget(); setSession(null); });
    // A reload keeps the session if this tab still holds a refresh token.
    if (!hasRefreshToken()) {
      setLoading(false);
      return;
    }
    resumeSession<Session>(() => setWaiting(true))
      .then((data) => setSession(data ? sessionOf(data as Session & Tokens) : null))
      .finally(() => setLoading(false));
  }, []);

  const signIn = useCallback(async (email: string, password: string) => {
    const data = await api<Session & Tokens>("/api/v1/showroom/auth/login", { body: { email, password } });
    storeTokens(data);
    forget();
    const s = sessionOf(data);
    setSession(s);
    return s;
  }, [forget]);

  const adoptSession = useCallback((data: Session & Tokens) => {
    storeTokens(data);
    forget();
    const s = sessionOf(data);
    setSession(s);
    return s;
  }, [forget]);

  const selectShowroom = useCallback(async (tenantId: string) => {
    const data = await api<Session & Tokens>("/api/v1/showroom/tenants/select", { body: { tenant_id: tenantId } });
    storeTokens(data);
    forget();
    setSession(sessionOf(data));
  }, [forget]);

  const signOut = useCallback(async () => {
    try {
      await api("/api/v1/showroom/auth/logout", { method: "POST" });
    } catch {
      /* signing out locally regardless */
    }
    clearTokens();
    forget();
    setSession(null);
  }, [forget]);

  const value = useMemo(() => ({ session, loading, waiting, signIn, selectShowroom, adoptSession, signOut }),
    [session, loading, waiting, signIn, selectShowroom, adoptSession, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

export function useRole(): Role | null {
  return useAuth().session?.active_tenant?.role ?? null;
}

export const isManager = (role: Role | null) => role === "OWNER" || role === "HEAD_OF_SALES";
