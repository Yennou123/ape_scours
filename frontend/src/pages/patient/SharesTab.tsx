import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import QRCode from "qrcode";

import { api } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { formatDate } from "../../utils/format";

interface ShareGrant {
  id: number;
  scope: string;
  created_at: string;
  expires_at: string;
  redeemed_at: string | null;
  revoked_at: string | null;
  is_usable: boolean;
  allows_write: boolean;
}

export default function SharesTab() {
  const { t, i18n } = useTranslation();
  const [shares, setShares] = useState<ShareGrant[]>([]);
  const [scope, setScope] = useState("read");
  const [ttlMinutes, setTtlMinutes] = useState(15);
  const [createdCode, setCreatedCode] = useState<string | null>(null);
  const [createdQr, setCreatedQr] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api<ShareGrant[]>("/api/patient/shares/");
      setShares(data);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!createdCode) {
      setCreatedQr(null);
      return;
    }
    let cancelled = false;
    void QRCode.toDataURL(createdCode, { margin: 1, width: 240 }).then((url) => {
      if (!cancelled) {
        setCreatedQr(url);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [createdCode]);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setCreatedCode(null);
    setCreatedQr(null);
    try {
      const data = await api<{ grant: ShareGrant; code: string }>(
        "/api/patient/shares/",
        { method: "POST", body: { scope, ttl_minutes: ttlMinutes } },
      );
      setCreatedCode(data.code);
      setMessage(t("patient.shares.created"));
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const revoke = async (grant: ShareGrant) => {
    setError(null);
    setMessage(null);
    try {
      await api(`/api/patient/shares/${grant.id}/revoke/`, { method: "POST" });
      setMessage(t("patient.shares.revoked"));
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.shares.title")}</h2>
      <p className="muted">{t("patient.shares.description")}</p>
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
      {createdCode ? (
        <div className="card">
          <p>{t("patient.shares.codeOnce")}</p>
          {createdQr ? (
            <img
              className="qr"
              src={createdQr}
              alt={t("patient.shares.qrLabel")}
            />
          ) : null}
          <p className="mono" style={{ fontSize: "1.4rem", fontWeight: 700 }}>
            {createdCode}
          </p>
        </div>
      ) : null}
      <form className="card" onSubmit={(event) => void create(event)}>
        <label>
          <span>{t("patient.shares.scope")}</span>
          <select value={scope} onChange={(event) => setScope(event.target.value)}>
            <option value="read">{t("patient.shares.scopes.read")}</option>
            <option value="read_write">{t("patient.shares.scopes.read_write")}</option>
          </select>
        </label>
        <label>
          <span>{t("patient.shares.ttl")}</span>
          <input
            type="number"
            min={1}
            max={1440}
            value={ttlMinutes}
            onChange={(event) => setTtlMinutes(Number(event.target.value))}
            required
          />
        </label>
        <button type="submit">{t("patient.shares.create")}</button>
      </form>
      {shares.length === 0 ? (
        <p className="muted">{t("patient.shares.empty")}</p>
      ) : (
        <ul className="list">
          {shares.map((grant) => (
            <li key={grant.id}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>{t(`patient.shares.scopes.${grant.scope}`)}</strong>
                <span className={`badge ${grant.is_usable ? "" : "danger"}`}>
                  {grant.is_usable ? t("patient.shares.active") : t("patient.shares.inactive")}
                </span>
              </div>
              <p className="muted">
                {t("patient.shares.expires")} {formatDate(grant.expires_at, i18n.language)}
              </p>
              {grant.is_usable ? (
                <button
                  type="button"
                  className="danger"
                  onClick={() => void revoke(grant)}
                >
                  {t("patient.shares.revoke")}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
