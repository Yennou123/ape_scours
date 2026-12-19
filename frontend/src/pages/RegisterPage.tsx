import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import { errorMessage } from "../api/errors";

export default function RegisterPage() {
  const { t } = useTranslation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api("/api/auth/register/", {
        method: "POST",
        body: { email, password },
      });
      setDone(true);
    } catch (caught) {
      setError(errorMessage(caught, t));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="card">
        <h1>{t("auth.register.title")}</h1>
        {done ? (
          <div className="banner notice" role="status">
            {t("auth.register.success")}
          </div>
        ) : null}
        {error ? (
          <div className="banner error" role="alert">
            {error}
          </div>
        ) : null}
        {!done ? (
          <form onSubmit={(event) => void submit(event)}>
            <label>
              <span>{t("auth.register.email")}</span>
              <input
                type="email"
                autoComplete="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                required
              />
            </label>
            <label>
              <span>{t("auth.register.password")}</span>
              <span className="hint">{t("auth.register.passwordHint")}</span>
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
              {t("auth.register.submit")}
            </button>
          </form>
        ) : null}
        <div className="stack" style={{ marginTop: "1rem" }}>
          <Link to="/login">{t("auth.register.haveAccount")}</Link>
        </div>
      </div>
    </div>
  );
}

export function VerifyEmailPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const [token, setToken] = useState(params.get("token") ?? "");
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const verify = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      await api("/api/auth/verify-email/", { method: "POST", body: { token } });
      setMessage(t("auth.verify.success"));
    } catch {
      setError(t("auth.verify.invalid"));
    } finally {
      setBusy(false);
    }
  };

  const resend = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      await api("/api/auth/resend-verification/", { method: "POST", body: { email } });
      setMessage(t("auth.verify.resent"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="card">
        <h1>{t("auth.verify.title")}</h1>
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
        <form onSubmit={(event) => void verify(event)}>
          <label>
            <span>{t("auth.recover.tokenLabel")}</span>
            <input
              value={token}
              onChange={(event) => setToken(event.target.value)}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("auth.verify.submit")}
          </button>
        </form>
        <hr />
        <form onSubmit={(event) => void resend(event)}>
          <label>
            <span>{t("auth.register.email")}</span>
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />
          </label>
          <button type="submit" className="secondary" disabled={busy}>
            {t("auth.verify.resend")}
          </button>
        </form>
      </div>
    </div>
  );
}
