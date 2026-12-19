import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, downloadFile } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { formatDate } from "../../utils/format";

interface DeletionRequest {
  id: number;
  reference: string;
  status: "pending" | "approved" | "rejected" | "completed";
  reason: string;
  requested_at: string;
  decided_at: string | null;
  completed_at: string | null;
}

export default function ExportTab() {
  const { t, i18n } = useTranslation();
  const [reason, setReason] = useState("");
  const [request, setRequest] = useState<DeletionRequest | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api<{ request: DeletionRequest | null }>(
        "/api/patient/account-deletion/",
      );
      setRequest(data.request);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const exportRecord = async () => {
    setError(null);
    setMessage(null);
    try {
      await downloadFile("/api/patient/export/", "dossier.json");
      setMessage(t("patient.export.audited"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const exportPdf = async () => {
    setError(null);
    setMessage(null);
    try {
      await downloadFile("/api/patient/export/pdf/", "ape-scours-record.pdf");
      setMessage(t("patient.export.audited"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const fileDeletion = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ request: DeletionRequest }>(
        "/api/patient/account-deletion/",
        { method: "POST", body: { reason } },
      );
      setRequest(data.request);
      setReason("");
      setMessage(t("patient.deletion.filed"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  return (
    <div className="stack">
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
        <h2>{t("patient.export.title")}</h2>
        <p className="muted">{t("patient.export.description")}</p>
        <div className="row">
          <button type="button" onClick={() => void exportRecord()}>
            {t("patient.export.button")}
          </button>
          <button type="button" className="secondary" onClick={() => void exportPdf()}>
            {t("patient.export.pdfButton")}
          </button>
        </div>
      </section>

      <section className="card">
        <h2>{t("patient.deletion.title")}</h2>
        <p className="muted">{t("patient.deletion.description")}</p>
        <form onSubmit={(event) => void fileDeletion(event)}>
          <label>
            <span>{t("patient.deletion.reason")}</span>
            <textarea
              maxLength={500}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <button type="submit" className="danger">
            {t("patient.deletion.submit")}
          </button>
        </form>
        <hr />
        <h3>{t("patient.deletion.current")}</h3>
        {request ? (
          <div>
            <p>
              <span className="badge">{t(`patient.deletion.status.${request.status}`)}</span>
            </p>
            <p className="mono">
              {t("patient.deletion.reference")}: {request.reference}
            </p>
            <p className="muted">
              {t("patient.deletion.requestedAt")}:{" "}
              {formatDate(request.requested_at, i18n.language)}
            </p>
            {request.decided_at ? (
              <p className="muted">
                {t("patient.deletion.decidedAt")}:{" "}
                {formatDate(request.decided_at, i18n.language)}
              </p>
            ) : null}
            {request.completed_at ? (
              <p className="muted">
                {t("patient.deletion.completedAt")}:{" "}
                {formatDate(request.completed_at, i18n.language)}
              </p>
            ) : null}
          </div>
        ) : (
          <p className="muted">{t("patient.deletion.none")}</p>
        )}
      </section>
    </div>
  );
}
