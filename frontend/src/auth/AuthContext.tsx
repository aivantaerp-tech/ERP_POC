import { createContext, useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { authApi } from '../api/auth';
import type { CurrentUser, LoginRequest } from '../api/auth';
import { refreshSession, setRefreshListener, setSessionExpiredHandler, tokenStore } from '../api/client';

export type AuthStatus = 'loading' | 'anonymous' | 'authenticated';

export interface AuthContextValue {
  status: AuthStatus;
  user: CurrentUser | null;
  login: (req: LoginRequest) => Promise<CurrentUser>;
  logout: () => Promise<void>;
  /** True if the user holds any of the given privilege codes. */
  can: (code: string | string[]) => boolean;
  markPasswordChanged: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

function isUser(v: unknown): v is CurrentUser {
  return !!v && typeof v === 'object' && 'id' in v && 'privileges' in v;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [status, setStatus] = useState<AuthStatus>(() => (tokenStore.getRefresh() ? 'loading' : 'anonymous'));

  const clearSession = useCallback(() => {
    tokenStore.clear();
    setUser(null);
    setStatus('anonymous');
    qc.clear();
  }, [qc]);

  useEffect(() => {
    setSessionExpiredHandler(clearSession);
    setRefreshListener((payload) => {
      if (isUser(payload.user)) setUser(payload.user);
    });
    return () => {
      setSessionExpiredHandler(null);
      setRefreshListener(null);
    };
  }, [clearSession]);

  // Resume a session after reload using the refresh token from sessionStorage.
  useEffect(() => {
    if (status !== 'loading') return;
    let cancelled = false;
    (async () => {
      const ok = await refreshSession();
      if (cancelled) return;
      if (!ok) {
        clearSession();
        return;
      }
      try {
        const me = await authApi.me();
        if (!cancelled) {
          setUser(me);
          setStatus('authenticated');
        }
      } catch {
        if (!cancelled) clearSession();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [status, clearSession]);

  const login = useCallback(async (req: LoginRequest) => {
    const res = await authApi.login(req);
    tokenStore.set(res.access_token, res.refresh_token);
    setUser(res.user);
    setStatus('authenticated');
    return res.user;
  }, []);

  const logout = useCallback(async () => {
    const rt = tokenStore.getRefresh();
    try {
      if (rt) await authApi.logout(rt);
    } catch {
      /* server-side revoke is best effort */
    }
    clearSession();
  }, [clearSession]);

  const can = useCallback(
    (code: string | string[]) => {
      if (!user) return false;
      const codes = Array.isArray(code) ? code : [code];
      return codes.some((c) => user.privileges.includes(c));
    },
    [user],
  );

  const markPasswordChanged = useCallback(() => {
    setUser((u) => (u ? { ...u, must_change_password: false } : u));
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ status, user, login, logout, can, markPasswordChanged }),
    [status, user, login, logout, can, markPasswordChanged],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
