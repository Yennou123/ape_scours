import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, downloadFile } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { formatBytes, formatDate } from "../../utils/format";

interface PatientDocument {
  uid: string;
  name: string;
  mime: string;
  size: number;
  created_at: string;
}

export default function DocumentsTab() {
  const { t, i18n } = useTranslation();
  const [documents, setDocuments] = useState<PatientDocument[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api<PatientDocument[]>("/api/patient/documents/");
      setDocuments(data);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const upload = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) {
      return;
    }
    setError(null);
    setMessage(null);
    const formData = new FormData();
    formData.append("file", file);
    try {
      await api("/api/patient/documents/", { method: "POST", formData });
      setFile(null);
      setMessage(t("patient.documents.uploaded"));
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const download = async (document: PatientDocument) => {
    setError(null);
    try {
      await downloadFile(`/api/patient/documents/${document.uid}/`, document.name);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const remove = async (document: PatientDocument) => {
    if (!window.confirm(t("patient.documents.deleteConfirm"))) {
      return;
    }
    setError(null);
    setMessage(null);
    try {
      await api(`/api/patient/documents/${document.uid}/`, { method: "DELETE" });
      setMessage(t("patient.documents.deleted"));
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.documents.title")}</h2>
      <p className="muted">{t("patient.documents.hint")}</p>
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
      <form className="card" onSubmit={(event) => void upload(event)}>
        <label>
          <span>{t("patient.documents.upload")}</span>
          <input
            type="file"
            accept="application/pdf,image/jpeg,image/png"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </label>
        <button type="submit" disabled={!file}>
          {t("patient.documents.upload")}
        </button>
      </form>
      {documents.length === 0 ? (
        <p className="muted">{t("patient.documents.empty")}</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t("patient.documents.name")}</th>
                <th>{t("patient.documents.type")}</th>
                <th>{t("patient.documents.size")}</th>
                <th>{t("patient.documents.date")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {documents.map((document) => (
                <tr key={document.uid}>
                  <td className="mono">{document.name}</td>
                  <td>{document.mime}</td>
                  <td>{formatBytes(document.size)}</td>
                  <td>{formatDate(document.created_at, i18n.language)}</td>
                  <td>
                    <div className="row">
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => void download(document)}
                      >
                        {t("patient.documents.download")}
                      </button>
                      <button
                        type="button"
                        className="danger"
                        onClick={() => void remove(document)}
                      >
                        {t("common.delete")}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
