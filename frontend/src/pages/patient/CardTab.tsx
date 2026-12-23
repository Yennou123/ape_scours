import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import QRCode from "qrcode";

import { api, downloadFile } from "../../api/client";
import { errorMessage } from "../../api/errors";

interface EmergencyCard {
  token: string;
  created_at: string;
  updated_at: string;
}

export default function CardTab() {
  const { t } = useTranslation();
  const [card, setCard] = useState<EmergencyCard | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api<EmergencyCard>("/api/patient/emergency-card/");
      setCard(data);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!card) {
      setQr(null);
      return;
    }
    let cancelled = false;
    void QRCode.toDataURL(card.token, { margin: 1, width: 240 }).then((url) => {
      if (!cancelled) {
        setQr(url);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [card]);

  const downloadPdf = async () => {
    setError(null);
    setMessage(null);
    try {
      await downloadFile(
        "/api/patient/emergency-card/pdf/",
        "ape-scours-emergency-card.pdf",
      );
      setMessage(t("patient.card.pdfDownloaded"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const regenerate = async () => {
    if (!window.confirm(t("patient.card.regenerateConfirm"))) {
      return;
    }
    setError(null);
    setMessage(null);
    try {
      const data = await api<EmergencyCard>("/api/patient/emergency-card/", {
        method: "POST",
      });
      setCard(data);
      setMessage(t("patient.card.regenerated"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.card.title")}</h2>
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
      <div className="card">
        <p className="muted">{t("patient.card.description")}</p>
        {card ? (
          <>
            {qr ? <img className="qr" src={qr} alt={t("patient.card.qrLabel")} /> : null}
            <label>
              <span>{t("patient.card.token")}</span>
              <input readOnly className="mono" value={card.token} />
            </label>
            <div className="row">
              <button type="button" onClick={() => void downloadPdf()}>
                {t("patient.card.downloadPdf")}
              </button>
              <button type="button" className="secondary" onClick={() => window.print()}>
                {t("patient.card.print")}
              </button>
              <button type="button" className="secondary" onClick={() => void regenerate()}>
                {t("patient.card.regenerate")}
              </button>
            </div>
          </>
        ) : (
          <p>{t("common.loading")}</p>
        )}
      </div>
    </div>
  );
}
