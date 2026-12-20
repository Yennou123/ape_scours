import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError } from "../../api/client";
import { errorMessage } from "../../api/errors";

interface PhoneStatus {
  phone_configured: boolean;
  phone_masked: string;
  phone_verified: boolean;
  sms_notifications_enabled: boolean;
}

const EMPTY_STATUS: PhoneStatus = {
  phone_configured: false,
  phone_masked: "",
  phone_verified: false,
  sms_notifications_enabled: false,
};

export default function PhoneNotificationsTab() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<PhoneStatus>(EMPTY_STATUS);
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [codePending, setCodePending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await api<PhoneStatus>("/api/patient/phone/"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const requestCode = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await api("/api/patient/phone/request-code/", {
        method: "POST",
        body: { phone },
      });
      setPhone("");
      setCodePending(true);
      setMessage(t("patient.phone.codeSent"));
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 503) {
        setError(t("patient.phone.unavailable"));
      } else if (caught instanceof ApiError && caught.status === 400) {
        setError(t("patient.phone.invalidPhone"));
      } else {
        setError(errorMessage(caught, t));
      }
    }
  };

  const verify = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const data = await api<PhoneStatus>("/api/patient/phone/verify/", {
        method: "POST",
        body: { code },
      });
      setStatus(data);
      setCode("");
      setCodePending(false);
      setMessage(t("patient.phone.verifiedMessage"));
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 400) {
        setError(t("patient.phone.invalidCode"));
      } else {
        setError(errorMessage(caught, t));
      }
    }
  };

  const toggleNotifications = async () => {
    setError(null);
    setMessage(null);
    const enabled = !status.sms_notifications_enabled;
    try {
      const data = await api<PhoneStatus>("/api/patient/phone/notifications/", {
        method: "POST",
        body: { enabled },
      });
      setStatus(data);
      setMessage(
        t(enabled ? "patient.phone.enabledMessage" : "patient.phone.disabledMessage"),
      );
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 400) {
        setError(t("patient.phone.enableHint"));
      } else {
        setError(errorMessage(caught, t));
      }
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.phone.title")}</h2>
      <p className="muted">{t("patient.phone.description")}</p>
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

      <section className="card">
        <h3>{t("patient.phone.statusTitle")}</h3>
        <p>
          {status.phone_configured
            ? t("patient.phone.masked", { phone: status.phone_masked })
            : t("patient.phone.noPhone")}
        </p>
        {status.phone_configured ? (
          <div className="row">
            <span className={`badge${status.phone_verified ? "" : " warn"}`}>
              {status.phone_verified
                ? t("patient.phone.verified")
                : t("patient.phone.notVerified")}
            </span>
            <span
              className={`badge${status.sms_notifications_enabled ? "" : " warn"}`}
            >
              {status.sms_notifications_enabled
                ? t("patient.phone.smsOn")
                : t("patient.phone.smsOff")}
            </span>
          </div>
        ) : null}
        <div style={{ marginTop: "0.75rem" }}>
          <button
            type="button"
            className="secondary"
            disabled={!status.phone_verified}
            onClick={() => void toggleNotifications()}
          >
            {status.sms_notifications_enabled
              ? t("patient.phone.disable")
              : t("patient.phone.enable")}
          </button>
        </div>
        {!status.phone_verified ? (
          <p className="muted">{t("patient.phone.enableHint")}</p>
        ) : null}
      </section>

      <form className="card" onSubmit={(event) => void requestCode(event)}>
        <h3>{t("patient.phone.requestTitle")}</h3>
        <label>
          <span>{t("patient.phone.phoneLabel")}</span>
          <input
            type="tel"
            autoComplete="tel"
            maxLength={32}
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            required
          />
        </label>
        <p className="muted">{t("patient.phone.phoneHint")}</p>
        <button type="submit">{t("patient.phone.request")}</button>
      </form>

      {codePending ? (
        <form className="card" onSubmit={(event) => void verify(event)}>
          <h3>{t("patient.phone.verifyTitle")}</h3>
          <label>
            <span>{t("patient.phone.codeLabel")}</span>
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              pattern="[0-9]{6}"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              required
            />
          </label>
          <button type="submit">{t("patient.phone.verify")}</button>
        </form>
      ) : null}
    </div>
  );
}
