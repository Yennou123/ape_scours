import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { errorMessage } from "../api/errors";
import { useAuth } from "../auth/context";
import {
  serializeAttestation,
  supportsPasskeys,
  toCreationOptions,
  type JsonObject,
} from "../auth/webauthn";
import { formatDate } from "../utils/format";

interface DeviceSession {
  id: number;
  user_agent: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  current: boolean;
}

interface Passkey {
  credential_id: string;
  label: string;
  created_at: string;
  last_used_at: string | null;
}

export default function SecurityPage() {
  const { t, i18n } = useTranslation();
  const { me, refresh } = useAuth();

  const [sessions, setSessions] = useState<DeviceSession[]>([]);
  const [passkeys, setPasskeys] = useState<Passkey[]>([]);
  const [label, setLabel] = useState("");
  const [totpSetup, setTotpSetup] = useState<{
    secret: string;
    provisioning_uri: string;
  } | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [sessionData, passkeyData] = await Promise.all([
        api<{ sessions: DeviceSession[] }>("/api/auth/sessions/"),
        api<{ credentials: Passkey[] }>("/api/auth/passkeys/"),
      ]);
      setSessions(sessionData.sessions);
      setPasskeys(passkeyData.credentials);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (action: () => Promise<void>, success?: string) => {
    setError(null);
    setMessage(null);
    try {
      await action();
      if (success) {
        setMessage(t(success));
      }
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const revokeSession = (id: number) =>
    run(async () => {
      await api(`/api/auth/sessions/${id}/`, { method: "DELETE" });
      await load();
    });

  const addPasskey = () =>
    run(async () => {
      if (!supportsPasskeys()) {
        throw new Error(t("auth.login.passkeyUnsupported"));
      }
      const options = await api<JsonObject>("/api/auth/passkeys/options/", {
        method: "POST",
        body: {},
      });
      const credential = await navigator.credentials.create({
        publicKey: toCreationOptions(options),
      });
      if (!credential) {
        throw new Error(t("errors.generic"));
      }
      await api("/api/auth/passkeys/register/", {
        method: "POST",
        body: {
          credential: serializeAttestation(credential as PublicKeyCredential),
          label,
        },
      });
      setLabel("");
      await load();
      await refresh();
    }, "security.passkeys.added");

  const removePasskey = (credentialId: string) =>
    run(async () => {
      await api(`/api/auth/passkeys/${encodeURIComponent(credentialId)}/`, {
        method: "DELETE",
      });
      await load();
    }, "security.passkeys.removed");

  const startTotp = () =>
    run(async () => {
      const data = await api<{ secret: string; provisioning_uri: string }>(
        "/api/auth/totp/setup/",
        { method: "POST", body: {} },
      );
      setTotpSetup(data);
    });

  const confirmTotp = (event: FormEvent) => {
    event.preventDefault();
    void run(async () => {
      await api("/api/auth/totp/verify/", { method: "POST", body: { code: totpCode } });
      setTotpCode("");
      setTotpSetup(null);
      await refresh();
    }, "security.totp.enabled");
  };

  const generateCodes = () =>
    run(async () => {
      const data = await api<{ codes: string[] }>("/api/auth/recovery-codes/", {
        method: "POST",
        body: {},
      });
      setCodes(data.codes);
    });

  return (
    <div className="stack">
      <h1>{t("security.title")}</h1>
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
        <h2>{t("security.sessions.title")}</h2>
        {sessions.length === 0 ? (
          <p className="muted">{t("security.sessions.empty")}</p>
        ) : (
          <ul className="list">
            {sessions.map((session) => (
              <li key={session.id}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong className="mono">{session.user_agent || "—"}</strong>
                  {session.current ? (
                    <span className="badge">{t("security.sessions.current")}</span>
                  ) : null}
                </div>
                <p className="muted">
                  {formatDate(session.last_seen_at, i18n.language)} ·{" "}
                  {formatDate(session.expires_at, i18n.language)}
                </p>
                {!session.current ? (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void revokeSession(session.id)}
                  >
                    {t("security.sessions.revoke")}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card">
        <h2>{t("security.passkeys.title")}</h2>
        <p className="muted">{t("security.passkeys.note")}</p>
        {passkeys.length === 0 ? (
          <p className="muted">{t("security.passkeys.empty")}</p>
        ) : (
          <ul className="list">
            {passkeys.map((passkey) => (
              <li key={passkey.credential_id}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{passkey.label || passkey.credential_id.slice(0, 12)}</strong>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void removePasskey(passkey.credential_id)}
                  >
                    {t("security.passkeys.remove")}
                  </button>
                </div>
                <p className="muted">
                  {formatDate(passkey.created_at, i18n.language)} ·{" "}
                  {formatDate(passkey.last_used_at, i18n.language)}
                </p>
              </li>
            ))}
          </ul>
        )}
        <label style={{ marginTop: "0.75rem" }}>
          <span>{t("security.passkeys.label")}</span>
          <input
            value={label}
            maxLength={64}
            onChange={(event) => setLabel(event.target.value)}
          />
        </label>
        <button type="button" onClick={() => void addPasskey()}>
          {t("security.passkeys.add")}
        </button>
      </section>

      <section className="card">
        <h2>{t("security.totp.title")}</h2>
        <p className="muted">
          {me?.totp_confirmed ? t("security.totp.enabled") : t("security.totp.disabled")}
        </p>
        {totpSetup ? (
          <>
            <label>
              <span>{t("security.totp.secret")}</span>
              <input readOnly value={totpSetup.secret} className="mono" />
            </label>
            <label>
              <span>{t("security.totp.uri")}</span>
              <input readOnly value={totpSetup.provisioning_uri} className="mono" />
            </label>
            <form onSubmit={confirmTotp}>
              <label>
                <span>{t("security.totp.code")}</span>
                <input
                  inputMode="numeric"
                  maxLength={10}
                  value={totpCode}
                  onChange={(event) => setTotpCode(event.target.value)}
                  required
                />
              </label>
              <button type="submit">{t("security.totp.confirm")}</button>
            </form>
          </>
        ) : (
          <button type="button" className="secondary" onClick={() => void startTotp()}>
            {t("security.totp.setup")}
          </button>
        )}
      </section>

      <section className="card">
        <h2>{t("security.recoveryCodes.title")}</h2>
        <p className="muted">{t("security.recoveryCodes.notice")}</p>
        <button type="button" className="secondary" onClick={() => void generateCodes()}>
          {t("security.recoveryCodes.generate")}
        </button>
        {codes ? (
          <div className="codes" style={{ marginTop: "0.75rem" }}>
            {codes.map((code) => (
              <span key={code}>{code}</span>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
