import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";

import { api, ApiError, clearCsrfToken } from "../api/client";
import { errorMessage } from "../api/errors";
import { useAuth } from "../auth/context";
import {
  serializeAssertion,
  supportsPasskeys,
  toRequestOptions,
  type JsonObject,
} from "../auth/webauthn";

interface LoginResponse {
  authenticated: boolean;
  role: string;
}

export default function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { refresh } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [secondFactor, setSecondFactor] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const finishLogin = async () => {
    await refresh();
    navigate("/", { replace: true });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api<LoginResponse>("/api/auth/login/", {
        method: "POST",
        body: { username, password, totp_code: totpCode },
      });
      clearCsrfToken();
      await finishLogin();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) {
        const data = caught.data as { second_factor_required?: boolean } | null;
        if (data?.second_factor_required) {
          setSecondFactor(true);
          setError(t("auth.login.secondFactorRequired"));
        } else {
          setError(t("errors.unauthorized"));
        }
      } else {
        setError(errorMessage(caught, t));
      }
    } finally {
      setBusy(false);
    }
  };

  const passkeyLogin = async () => {
    setError(null);
    setBusy(true);
    try {
      if (!supportsPasskeys()) {
        setError(t("auth.login.passkeyUnsupported"));
        return;
      }
      const options = await api<JsonObject>("/api/auth/passkeys/login/options/", {
        method: "POST",
        body: { username },
      });
      const credential = await navigator.credentials.get({
        publicKey: toRequestOptions(options),
      });
      if (!credential) {
        setError(t("errors.unauthorized"));
        return;
      }
      await api<LoginResponse>("/api/auth/passkeys/login/", {
        method: "POST",
        body: { credential: serializeAssertion(credential as PublicKeyCredential) },
      });
      clearCsrfToken();
      await finishLogin();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) {
        setError(t("errors.unauthorized"));
      } else {
        setError(errorMessage(caught, t));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="card">
        <h1>{t("auth.login.title")}</h1>
        {error ? (
          <div className="banner error" role="alert">
            {error}
          </div>
        ) : null}
        <form onSubmit={(event) => void submit(event)}>
          <label>
            <span>{t("auth.login.username")}</span>
            <input
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              required
            />
          </label>
          <label>
            <span>{t("auth.login.password")}</span>
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          {secondFactor ? (
            <label>
              <span>{t("auth.login.totp")}</span>
              <span className="hint">{t("auth.login.totpHint")}</span>
              <input
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={10}
                value={totpCode}
                onChange={(event) => setTotpCode(event.target.value)}
                required
              />
            </label>
          ) : null}
          <div className="stack">
            <button type="submit" disabled={busy}>
              {t("auth.login.submit")}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => void passkeyLogin()}
              disabled={busy}
            >
              {t("auth.login.passkey")}
            </button>
          </div>
        </form>
        <div className="stack" style={{ marginTop: "1rem" }}>
          <Link to="/register">{t("auth.login.registerLink")}</Link>
          <Link to="/recover">{t("auth.login.recoverLink")}</Link>
          <Link to="/activate">{t("auth.login.activateLink")}</Link>
        </div>
      </div>
    </div>
  );
}
