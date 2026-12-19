import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import { errorMessage } from "../api/errors";

export default function ActivatePage() {
  const { t } = useTranslation();
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api("/api/activate/", {
        method: "POST",
        body: { code, password },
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
        <h1>{t("auth.activate.title")}</h1>
        {done ? (
          <div className="banner notice" role="status">
            {t("auth.activate.success")}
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
              <span>{t("auth.activate.code")}</span>
              <input
                value={code}
                onChange={(event) => setCode(event.target.value)}
                required
              />
            </label>
            <label>
              <span>{t("auth.activate.password")}</span>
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
              {t("auth.activate.submit")}
            </button>
          </form>
        ) : null}
        <div className="stack" style={{ marginTop: "1rem" }}>
          <Link to="/login">{t("auth.login.title")}</Link>
        </div>
      </div>
    </div>
  );
}
