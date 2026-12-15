import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Tokens } from "../api/client";
import { A, api, clearTokens, hasRefreshToken, resumeSession, setSignedOutHandler, storeTokens } from "./api";

export interface Admin {
  id: string;
  email: string;
}

interface AdminAuthState {
  admin: Admin | null;
  loading: boolean;
  /** Still loading because the server can't be reached. */
  waiting: boolean;
  /** Called once two-step verification has produced tokens. */
  completeSignIn: (tokens: Tokens) => Promise<void>;
  signOut: () => Promise<void>;
  /** Set when the admin signed in with a recovery code; shown until dismissed. */
  recoveryCodesLeft: number | null;
  setRecoveryCodesLeft: (n: number | null) => void;
}

const Ctx = createContext<AdminAuthState | null>(null);

export function AdminAuthProvider({ children }: { children: ReactNode }) {
  const [admin, setAdmin] = useState<Admin | null>(null);
  const [loading, setLoading] = useState(true);
  const [waiting, setWaiting] = useState(false);
  const [recoveryCodesLeft, setRecoveryCodesLeft] = useState<number | null>(null);
  const queryClient = useQueryClient();
  const forget = useCallback(() => queryClient.clear(), [queryClient]);

  useEffect(() => {
    setSignedOutHandler(() => { forget(); setAdmin(null); });
    if (!hasRefreshToken()) {
      setLoading(false);
      return;
    }
    resumeSession(() => setWaiting(true))
      .then((tokens) => (tokens ? api<Admin>(`${A}/me`) : null))
      .then((me) => setAdmin(me))
      .catch(() => setAdmin(null))
      .finally(() => setLoading(false));
  }, [forget]);

  const completeSignIn = useCallback(async (tokens: Tokens) => {
    storeTokens(tokens);
    forget();
    setAdmin(await api<Admin>(`${A}/me`));
  }, [forget]);

  const signOut = useCallback(async () => {
    try {
      await api(`${A}/auth/logout`, { method: "POST" });
    } catch {
      /* signing out locally regardless */
    }
    clearTokens();
    forget();
    setRecoveryCodesLeft(null);
    setAdmin(null);
  }, [forget]);

  const value = useMemo(() => ({ admin, loading, waiting, completeSignIn, signOut, recoveryCodesLeft, setRecoveryCodesLeft }),
    [admin, loading, waiting, completeSignIn, signOut, recoveryCodesLeft]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAdminAuth(): AdminAuthState {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useAdminAuth must be used inside AdminAuthProvider");
  return ctx;
}
