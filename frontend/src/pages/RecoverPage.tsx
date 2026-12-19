import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import { errorMessage } from "../api/errors";

export function RecoverPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [token, setToken] = useState(params.get("token") ?? "");
  const [password, setPassword] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const requestRecovery = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api("/api/auth/recovery/request/", {
        method: "POST",
        body: { email },
      });
      setMessage(t("auth.recover.requested"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    } finally {
      setBusy(false);
    }
  };

  const completeRecovery = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      const data = await api<{ reset: boolean; recoveryCodes: string[] }>(
        "/api/auth/recovery/complete/",
        { method: "POST", body: { token, password } },
      );
      setCodes(data.recoveryCodes);
      setMessage(t("auth.recover.completed"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="card">
        <h1>{t("auth.recover.title")}</h1>
        <p className="muted">{t("auth.recover.intro")}</p>
        {message ? (
          <div className="banner notice" role="status">
            {message}
          </div>
        ) : null}
        {error ? (
          <div className="banner error" role="alert">
            {error}
          </div>
        ) : null}
        <form onSubmit={(event) => void requestRecovery(event)}>
          <label>
            <span>{t("auth.register.email")}</span>
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("auth.recover.requestSubmit")}
          </button>
        </form>
        <hr />
        <form onSubmit={(event) => void completeRecovery(event)}>
          <label>
            <span>{t("auth.recover.tokenLabel")}</span>
            <input
              value={token}
              onChange={(event) => setToken(event.target.value)}
              required
            />
          </label>
          <label>
            <span>{t("auth.recover.newPassword")}</span>
            <input
              type="password"
              autoComplete="new-password"
              minLength={12}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("auth.recover.completeSubmit")}
          </button>
        </form>
        {codes ? (
          <div style={{ marginTop: "1rem" }}>
            <p>{t("auth.recover.recoveryCodesHint")}</p>
            <div className="codes">
              {codes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
          </div>
        ) : null}
        <div className="stack" style={{ marginTop: "1rem" }}>
          <Link to="/login">{t("auth.login.title")}</Link>
        </div>
      </div>
    </div>
  );
}
