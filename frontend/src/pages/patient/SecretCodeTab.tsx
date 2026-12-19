import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError } from "../../api/client";
import { errorMessage } from "../../api/errors";

export default function SecretCodeTab() {
  const { t } = useTranslation();
  const [newCode, setNewCode] = useState("");
  const [currentCode, setCurrentCode] = useState("");
  const [verifyCode, setVerifyCode] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleError = (caught: unknown) => {
    if (caught instanceof ApiError && caught.status === 423) {
      setError(t("patient.secret.locked"));
    } else if (caught instanceof ApiError && caught.status === 400) {
      setError(t("patient.secret.invalid"));
    } else {
      setError(errorMessage(caught, t));
    }
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await api("/api/patient/secret-code/", {
        method: "POST",
        body: { code: newCode, current_code: currentCode },
      });
      setNewCode("");
      setCurrentCode("");
      setMessage(t("patient.secret.saved"));
    } catch (caught) {
      handleError(caught);
    }
  };

  const verify = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await api("/api/patient/secret-code/verify/", {
        method: "POST",
        body: { code: verifyCode },
      });
      setVerifyCode("");
      setMessage(t("patient.secret.valid"));
    } catch (caught) {
      handleError(caught);
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.secret.title")}</h2>
      <p className="muted">{t("patient.secret.description")}</p>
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
      <form className="card" onSubmit={(event) => void save(event)}>
        <label>
          <span>{t("patient.secret.newCode")}</span>
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            minLength={6}
            maxLength={12}
            value={newCode}
            onChange={(event) => setNewCode(event.target.value)}
            required
          />
        </label>
        <label>
          <span>{t("patient.secret.currentCode")}</span>
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            value={currentCode}
            onChange={(event) => setCurrentCode(event.target.value)}
          />
        </label>
        <button type="submit">{t("patient.secret.save")}</button>
      </form>
      <form className="card" onSubmit={(event) => void verify(event)}>
        <h3>{t("patient.secret.verifyTitle")}</h3>
        <label>
          <span>{t("patient.secret.newCode")}</span>
          <input
            type="password"
            inputMode="numeric"
            autoComplete="off"
            value={verifyCode}
            onChange={(event) => setVerifyCode(event.target.value)}
            required
          />
        </label>
        <button type="submit" className="secondary">
          {t("patient.secret.verifyButton")}
        </button>
      </form>
    </div>
  );
}
