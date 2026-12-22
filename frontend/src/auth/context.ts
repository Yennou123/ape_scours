import { createContext, useContext } from "react";

import type { Language } from "../i18n";

export type Role = "patient" | "doctor" | "hospital_admin" | "super_admin";

export interface Me {
  username: string;
  role: Role;
  totp_confirmed: boolean;
  language?: Language;
}

export interface AuthValue {
  me: Me | null;
  loading: boolean;
  refresh: () => Promise<Me | null>;
  logout: () => Promise<void>;
}

export const AuthContext = createContext<AuthValue | null>(null);

export function useAuth(): AuthValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return context;
}
