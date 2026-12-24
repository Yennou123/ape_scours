import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, downloadFile } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { useAuth } from "../../auth/context";
import QrScanner from "../../components/QrScanner";
import { formatBytes, formatDate } from "../../utils/format";

interface DoctorEntry {
  uid: string;
  entry_type: string;
  payload: Record<string, unknown>;
  include_in_emergency: boolean;
  validation_status: "declared" | "validated";
  validated_by_name: string;
  validated_hospital_name: string;
  validated_at: string | null;
  created_at: string;
  updated_at: string;
}

interface DoctorDocument {
  uid: string;
  name: string;
  mime: string;
  size: number;
  created_at: string;
}

interface ShareRedeemed {
  patient: number;
  scope: string;
  expires_at: string;
  allows_write: boolean;
}

interface EmergencyOpened {
  id: number;
  patient: number;
  reason: string;
  expires_at: string;
}

interface HistoryItem {
  kind: string;
  id: number;
  patient_id: number;
  reason?: string;
  comment?: string;
  scope?: string;
  started_at?: string;
  redeemed_at?: string;
  expires_at: string;
  ended_at?: string | null;
  active: boolean;
}

interface HistoryPage {
  next: string | null;
  previous: string | null;
  results: HistoryItem[];
}

const REASONS = [
  "unconscious",
  "accident",
  "incapacitated",
  "life_threatening",
  "other",
] as const;

const ENTRY_TYPES = [
  "blood_group",
  "allergy",
  "condition",
  "medication",
  "history",
  "emergency_contact",
] as const;

function relativePath(url: string | null): string | null {
  if (!url) {
    return null;
  }
  try {
    const parsed = new URL(url, window.location.origin);
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return url;
  }
}

function EntriesView({ entries }: { entries: DoctorEntry[] }) {
  const { t, i18n } = useTranslation();
  if (entries.length === 0) {
    return <p className="muted">{t("doctor.entries.empty")}</p>;
  }
  return (
    <ul className="list">
      {entries.map((entry) => (
        <li key={entry.uid}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <strong>{t(`entryTypes.${entry.entry_type}`)}</strong>
            <span className="muted">{formatDate(entry.updated_at, i18n.language)}</span>
          </div>
          <p>
            {entry.validation_status === "validated" ? (
              <span className="badge">
                {t("entryValidation.validatedBy", {
                  name: entry.validated_by_name,
                  hospital: entry.validated_hospital_name,
                })}
              </span>
            ) : (
              <span className="badge">{t("entryValidation.declared")}</span>
            )}
          </p>
          <pre className="payload">{JSON.stringify(entry.payload, null, 2)}</pre>
        </li>
      ))}
    </ul>
  );
}

export default function DoctorDashboard() {
  const { t, i18n } = useTranslation();
  const { me } = useAuth();
  const [tab, setTab] = useState<"share" | "emergency" | "history">("share");

  const [shareCode, setShareCode] = useState("");
  const [scanOpen, setScanOpen] = useState(false);
  const [share, setShare] = useState<ShareRedeemed | null>(null);
  const [emergencyToken, setEmergencyToken] = useState("");
  const [emergencyReason, setEmergencyReason] = useState<string>("unconscious");
  const [emergencyComment, setEmergencyComment] = useState("");
  const [emergency, setEmergency] = useState<EmergencyOpened | null>(null);
  const [shareEntries, setShareEntries] = useState<DoctorEntry[] | null>(null);
  const [emergencyEntries, setEmergencyEntries] = useState<DoctorEntry[] | null>(
    null,
  );
  const [documents, setDocuments] = useState<DoctorDocument[] | null>(null);
  const [newEntryType, setNewEntryType] = useState<string>("allergy");
  const [newEntryPayload, setNewEntryPayload] = useState(
    '{"substance": "", "gravite": ""}',
  );
  const [history, setHistory] = useState<HistoryPage | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(
    async (path = "/api/doctor/access-history/") => {
      try {
        setHistory(await api<HistoryPage>(path));
      } catch (caught) {
        setError(errorMessage(caught, t));
      }
    },
    [t],
  );

  useEffect(() => {
    if (tab === "history") {
      void loadHistory();
    }
  }, [tab, loadHistory]);

  const redeem = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setShare(null);
    setShareEntries(null);
    setDocuments(null);
    try {
      const data = await api<ShareRedeemed>("/api/doctor/shares/redeem/", {
        method: "POST",
        body: { code: shareCode },
      });
      setShare(data);
      setMessage(t("doctor.share.redeemed"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const openEmergency = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setEmergency(null);
    setEmergencyEntries(null);
    try {
      const data = await api<EmergencyOpened>("/api/doctor/emergency-access/", {
        method: "POST",
        body: {
          card_token: emergencyToken,
          reason: emergencyReason,
          comment: emergencyComment,
        },
      });
      setEmergency(data);
      setMessage(t("doctor.emergency.opened"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const closeEmergency = async () => {
    if (!emergency) {
      return;
    }
    setError(null);
    try {
      await api(`/api/doctor/emergency-access/${emergency.id}/close/`, {
        method: "POST",
      });
      setMessage(t("doctor.emergency.closed"));
      setEmergency(null);
      setEmergencyEntries(null);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const showShareEntries = async (patientId: number) => {
    setError(null);
    try {
      setShareEntries(
        await api<DoctorEntry[]>(`/api/doctor/patients/${patientId}/entries/`),
      );
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const showEmergencyEntries = async (patientId: number) => {
    setError(null);
    try {
      setEmergencyEntries(
        await api<DoctorEntry[]>(`/api/doctor/patients/${patientId}/entries/`),
      );
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const loadDocuments = async (patientId: number) => {
    setError(null);
    try {
      setDocuments(
        await api<DoctorDocument[]>(
          `/api/doctor/patients/${patientId}/documents/`,
        ),
      );
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const downloadDocument = async (
    patientId: number,
    document: DoctorDocument,
  ) => {
    setError(null);
    try {
      await downloadFile(
        `/api/doctor/patients/${patientId}/documents/${document.uid}/`,
        document.name,
      );
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const addValidatedEntry = async (event: FormEvent, patientId: number) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    let payload: unknown;
    try {
      payload = JSON.parse(newEntryPayload);
    } catch {
      setError(t("patient.entries.invalidJson"));
      return;
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      setError(t("patient.entries.invalidJson"));
      return;
    }
    try {
      await api(`/api/doctor/patients/${patientId}/entries/`, {
        method: "POST",
        body: { entry_type: newEntryType, payload },
      });
      setMessage(t("doctor.share.entryAdded"));
      setNewEntryPayload('{"substance": "", "gravite": ""}');
      await showShareEntries(patientId);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const nextPath = relativePath(history?.next ?? null);
  const previousPath = relativePath(history?.previous ?? null);

  const selectTab = (next: "share" | "emergency" | "history") => {
    setScanOpen(false);
    setTab(next);
  };

  return (
    <div>
      <h1>{t("dashboard.welcome", { username: me?.username ?? "" })}</h1>
      <p className="muted">{t("dashboard.role", { role: t("roles.doctor") })}</p>
      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "share"}
          aria-current={tab === "share"}
          onClick={() => selectTab("share")}
        >
          {t("doctor.share.title")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "emergency"}
          aria-current={tab === "emergency"}
          onClick={() => selectTab("emergency")}
        >
          {t("doctor.emergency.title")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "history"}
          aria-current={tab === "history"}
          onClick={() => selectTab("history")}
        >
          {t("doctor.history.title")}
        </button>
      </div>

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

      {tab === "share" ? (
        <section className="stack">
          <div className="card">
            <h2>{t("doctor.share.title")}</h2>
            <p className="muted">{t("doctor.share.description")}</p>
            <form onSubmit={(event) => void redeem(event)}>
              <label>
                <span>{t("doctor.share.code")}</span>
                <input
                  className="mono"
                  value={shareCode}
                  onChange={(event) => setShareCode(event.target.value)}
                  required
                />
              </label>
              <div className="row">
                <button type="submit">{t("doctor.share.redeem")}</button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    setError(null);
                    setMessage(null);
                    setScanOpen((open) => !open);
                  }}
                >
                  {t("doctor.share.scan")}
                </button>
              </div>
            </form>
            {scanOpen ? (
              <QrScanner
                onDetected={(code) => {
                  setShareCode(code);
                  setScanOpen(false);
                  setError(null);
                  setMessage(t("doctor.share.scanDetected"));
                }}
                onCancel={() => setScanOpen(false)}
              />
            ) : null}
          </div>
          {share ? (
            <div className="card">
              <p>
                <strong>{t("doctor.share.patientId")}:</strong> {share.patient}
              </p>
              <p>
                <strong>{t("doctor.share.scope")}:</strong>{" "}
                {t(`patient.shares.scopes.${share.scope}`)}
              </p>
              <p>
                <strong>{t("doctor.share.expires")}:</strong>{" "}
                {formatDate(share.expires_at, i18n.language)}
              </p>
              <p className="muted">
                {share.allows_write
                  ? t("doctor.share.readWriteNote")
                  : t("doctor.share.readOnlyNote")}
              </p>
              <div className="row">
                <button
                  type="button"
                  onClick={() => void showShareEntries(share.patient)}
                >
                  {t("doctor.share.viewFile")}
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => void loadDocuments(share.patient)}
                >
                  {t("doctor.share.viewDocuments")}
                </button>
              </div>
            </div>
          ) : null}
          {share && shareEntries ? (
            <div className="card">
              <h3>{t("doctor.share.entriesTitle")}</h3>
              <EntriesView entries={shareEntries} />
            </div>
          ) : null}
          {share && share.allows_write ? (
            <form
              className="card"
              onSubmit={(event) => void addValidatedEntry(event, share.patient)}
            >
              <h3>{t("doctor.share.addEntryTitle")}</h3>
              <label>
                <span>{t("patient.entries.type")}</span>
                <select
                  value={newEntryType}
                  onChange={(event) => setNewEntryType(event.target.value)}
                >
                  {ENTRY_TYPES.map((type) => (
                    <option key={type} value={type}>
                      {t(`entryTypes.${type}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>{t("patient.entries.payload")}</span>
                <span className="hint">{t("patient.entries.payloadHint")}</span>
                <textarea
                  value={newEntryPayload}
                  onChange={(event) => setNewEntryPayload(event.target.value)}
                  dir="ltr"
                  required
                />
              </label>
              <button type="submit">{t("doctor.share.addEntry")}</button>
            </form>
          ) : null}
          {share && documents ? (
            <div className="card">
              <h3>{t("doctor.share.documentsTitle")}</h3>
              {documents.length === 0 ? (
                <p className="muted">{t("doctor.share.noDocuments")}</p>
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
                            <button
                              type="button"
                              className="secondary"
                              onClick={() =>
                                void downloadDocument(share.patient, document)
                              }
                            >
                              {t("patient.documents.download")}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ) : null}
        </section>
      ) : null}

      {tab === "emergency" ? (
        <section className="stack">
          <div className="card">
            <h2>{t("doctor.emergency.title")}</h2>
            <p className="muted">{t("doctor.emergency.description")}</p>
            {!emergency ? (
              <form onSubmit={(event) => void openEmergency(event)}>
                <label>
                  <span>{t("doctor.emergency.cardToken")}</span>
                  <input
                    className="mono"
                    value={emergencyToken}
                    onChange={(event) => setEmergencyToken(event.target.value)}
                    required
                  />
                </label>
                <label>
                  <span>{t("doctor.emergency.reason")}</span>
                  <select
                    value={emergencyReason}
                    onChange={(event) => setEmergencyReason(event.target.value)}
                  >
                    {REASONS.map((reason) => (
                      <option key={reason} value={reason}>
                        {t(`doctor.emergency.reasons.${reason}`)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  <span>{t("doctor.emergency.comment")}</span>
                  <textarea
                    maxLength={500}
                    value={emergencyComment}
                    onChange={(event) => setEmergencyComment(event.target.value)}
                  />
                </label>
                <button type="submit" className="danger">
                  {t("doctor.emergency.open")}
                </button>
              </form>
            ) : (
              <div>
                <p>
                  <strong>{t("doctor.emergency.patientId")}:</strong>{" "}
                  {emergency.patient}
                </p>
                <p>
                  <strong>{t("doctor.emergency.reason")}:</strong>{" "}
                  {t(`doctor.emergency.reasons.${emergency.reason}`)}
                </p>
                <p>
                  <strong>{t("doctor.emergency.expires")}:</strong>{" "}
                  {formatDate(emergency.expires_at, i18n.language)}
                </p>
                <div className="row">
                  <button
                    type="button"
                    onClick={() => void showEmergencyEntries(emergency.patient)}
                  >
                    {t("doctor.emergency.viewSheet")}
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void closeEmergency()}
                  >
                    {t("doctor.emergency.close")}
                  </button>
                </div>
              </div>
            )}
          </div>
          {emergencyEntries ? (
            <div className="card">
              <h3>{t("doctor.emergency.sheetTitle")}</h3>
              <EntriesView entries={emergencyEntries} />
            </div>
          ) : null}
        </section>
      ) : null}

      {tab === "history" ? (
        <section className="stack">
          <h2>{t("doctor.history.title")}</h2>
          {history && history.results.length === 0 ? (
            <p className="muted">{t("doctor.history.empty")}</p>
          ) : null}
          {history && history.results.length > 0 ? (
            <div className="table-wrap card">
              <table>
                <thead>
                  <tr>
                    <th>{t("doctor.history.kind")}</th>
                    <th>{t("doctor.history.patient")}</th>
                    <th>{t("doctor.history.started")}</th>
                    <th>{t("doctor.history.expires")}</th>
                    <th>{t("doctor.history.active")}</th>
                  </tr>
                </thead>
                <tbody>
                  {history.results.map((item) => (
                    <tr key={`${item.kind}-${item.id}`}>
                      <td>{t(`doctor.history.kinds.${item.kind}`)}</td>
                      <td>{item.patient_id}</td>
                      <td>
                        {formatDate(
                          item.started_at ?? item.redeemed_at ?? null,
                          i18n.language,
                        )}
                      </td>
                      <td>{formatDate(item.expires_at, i18n.language)}</td>
                      <td>
                        <span className={`badge ${item.active ? "" : "danger"}`}>
                          {item.active
                            ? t("doctor.history.active")
                            : t("doctor.history.inactive")}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          <div className="row">
            <button
              type="button"
              className="secondary"
              disabled={!previousPath}
              onClick={() => previousPath && void loadHistory(previousPath)}
            >
              {t("hadmin.log.prev")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={!nextPath}
              onClick={() => nextPath && void loadHistory(nextPath)}
            >
              {t("hadmin.log.next")}
            </button>
          </div>
        </section>
      ) : null}
    </div>
  );
}
