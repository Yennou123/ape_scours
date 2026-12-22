import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, ApiError, clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import { AuthContext, type AuthValue, type Me } from "./context";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async (): Promise<Me | null> => {
    try {
      const current = await api<Me>("/api/auth/me/");
      setMe(current);
      if (current.language && current.language !== i18n.language) {
        void i18n.changeLanguage(current.language);
      }
      return current;
    } catch (error) {
      if (error instanceof ApiError && [401, 403].includes(error.status)) {
        setMe(null);
        return null;
      }
      setMe(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const logout = useCallback(async (): Promise<void> => {
    try {
      await api<void>("/api/auth/logout/", { method: "POST" });
    } catch {
      // The local session state is cleared even when the server is unreachable.
    } finally {
      clearCsrfToken();
      setMe(null);
    }
  }, []);

  const value = useMemo<AuthValue>(
    () => ({ me, loading, refresh, logout }),
    [me, loading, refresh, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
