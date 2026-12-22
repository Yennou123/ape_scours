import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { formatDate } from "../../utils/format";

interface MedicalEntry {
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

const ENTRY_TYPES = [
  "blood_group",
  "allergy",
  "condition",
  "medication",
  "history",
  "emergency_contact",
] as const;

export default function EntriesTab() {
  const { t, i18n } = useTranslation();
  const [entries, setEntries] = useState<MedicalEntry[]>([]);
  const [editingUid, setEditingUid] = useState<string | null>(null);
  const [entryType, setEntryType] = useState<string>("allergy");
  const [payloadText, setPayloadText] = useState('{"substance": "", "gravite": ""}');
  const [contactName, setContactName] = useState("");
  const [contactPhone, setContactPhone] = useState("");
  const [contactRelationship, setContactRelationship] = useState("");
  const [contactNotifySms, setContactNotifySms] = useState(false);
  const [includeInEmergency, setIncludeInEmergency] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isContact = entryType === "emergency_contact";

  const load = useCallback(async () => {
    try {
      const data = await api<MedicalEntry[]>("/api/patient/entries/");
      setEntries(data);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const resetForm = () => {
    setEditingUid(null);
    setEntryType("allergy");
    setPayloadText('{"substance": "", "gravite": ""}');
    setContactName("");
    setContactPhone("");
    setContactRelationship("");
    setContactNotifySms(false);
    setIncludeInEmergency(false);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    let payload: Record<string, unknown>;
    if (isContact) {
      if (!contactName.trim() || !contactPhone.trim()) {
        setError(t("patient.entries.contactRequired"));
        return;
      }
      payload = {
        name: contactName.trim(),
        phone: contactPhone.trim(),
        relationship: contactRelationship.trim(),
        notify_sms: contactNotifySms,
      };
    } else {
      let parsed: unknown;
      try {
        parsed = JSON.parse(payloadText);
      } catch {
        setError(t("patient.entries.invalidJson"));
        return;
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setError(t("patient.entries.invalidJson"));
        return;
      }
      payload = parsed as Record<string, unknown>;
    }
    try {
      if (editingUid) {
        await api(`/api/patient/entries/${editingUid}/`, {
          method: "PATCH",
          body: { entry_type: entryType, payload, include_in_emergency: includeInEmergency },
        });
        setMessage(t("patient.entries.updated"));
      } else {
        await api("/api/patient/entries/", {
          method: "POST",
          body: { entry_type: entryType, payload, include_in_emergency: includeInEmergency },
        });
        setMessage(t("patient.entries.saved"));
      }
      resetForm();
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const edit = (entry: MedicalEntry) => {
    setEditingUid(entry.uid);
    setEntryType(entry.entry_type);
    setPayloadText(JSON.stringify(entry.payload, null, 2));
    if (entry.entry_type === "emergency_contact") {
      const contact = entry.payload as Record<string, unknown>;
      setContactName(typeof contact.name === "string" ? contact.name : "");
      setContactPhone(typeof contact.phone === "string" ? contact.phone : "");
      setContactRelationship(
        typeof contact.relationship === "string" ? contact.relationship : "",
      );
      setContactNotifySms(contact.notify_sms === true);
    }
    setIncludeInEmergency(entry.include_in_emergency);
    setMessage(null);
    setError(null);
  };

  const remove = async (entry: MedicalEntry) => {
    if (!window.confirm(t("patient.entries.deleteConfirm"))) {
      return;
    }
    setError(null);
    setMessage(null);
    try {
      await api(`/api/patient/entries/${entry.uid}/`, { method: "DELETE" });
      if (editingUid === entry.uid) {
        resetForm();
      }
      setMessage(t("patient.entries.deleted"));
      await load();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  return (
    <div className="stack">
      <h2>{t("patient.entries.title")}</h2>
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

      <form className="card" onSubmit={(event) => void submit(event)}>
        <h3>{editingUid ? t("patient.entries.edit") : t("common.add")}</h3>
        <label>
          <span>{t("patient.entries.type")}</span>
          <select value={entryType} onChange={(event) => setEntryType(event.target.value)}>
            {ENTRY_TYPES.map((type) => (
              <option key={type} value={type}>
                {t(`entryTypes.${type}`)}
              </option>
            ))}
          </select>
        </label>
        {isContact ? (
          <>
            <label>
              <span>{t("patient.entries.contactName")}</span>
              <input
                value={contactName}
                onChange={(event) => setContactName(event.target.value)}
              />
            </label>
            <label>
              <span>{t("patient.entries.contactPhone")}</span>
              <span className="hint">{t("patient.entries.contactHint")}</span>
              <input
                type="tel"
                value={contactPhone}
                onChange={(event) => setContactPhone(event.target.value)}
                dir="ltr"
                placeholder="+212600000000"
              />
            </label>
            <label>
              <span>{t("patient.entries.contactRelationship")}</span>
              <input
                value={contactRelationship}
                onChange={(event) => setContactRelationship(event.target.value)}
              />
            </label>
            <label className="row">
              <input
                type="checkbox"
                checked={contactNotifySms}
                onChange={(event) => setContactNotifySms(event.target.checked)}
                style={{ width: "auto", minHeight: "auto" }}
              />
              <span>{t("patient.entries.contactNotifySms")}</span>
            </label>
          </>
        ) : (
          <label>
            <span>{t("patient.entries.payload")}</span>
            <span className="hint">{t("patient.entries.payloadHint")}</span>
            <textarea
              value={payloadText}
              onChange={(event) => setPayloadText(event.target.value)}
              dir="ltr"
              required
            />
          </label>
        )}
        <label className="row">
          <input
            type="checkbox"
            checked={includeInEmergency}
            onChange={(event) => setIncludeInEmergency(event.target.checked)}
            style={{ width: "auto", minHeight: "auto" }}
          />
          <span>{t("patient.entries.inEmergency")}</span>
        </label>
        <div className="row">
          <button type="submit">{t("common.save")}</button>
          {editingUid ? (
            <button type="button" className="secondary" onClick={resetForm}>
              {t("common.cancel")}
            </button>
          ) : null}
        </div>
      </form>

      {entries.length === 0 ? (
        <p className="muted">{t("patient.entries.empty")}</p>
      ) : (
        <ul className="list">
          {entries.map((entry) => (
            <li key={entry.uid}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>{t(`entryTypes.${entry.entry_type}`)}</strong>
                <span className="row" style={{ gap: "0.5rem" }}>
                  {entry.include_in_emergency ? (
                    <span className="badge warn">{t("patient.entries.emergencyBadge")}</span>
                  ) : null}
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
                </span>
              </div>
              {entry.entry_type === "emergency_contact" ? (
                <div className="stack">
                  <p>
                    <strong>{String(entry.payload.name ?? "")}</strong>{" "}
                    <span dir="ltr">{String(entry.payload.phone ?? "")}</span>
                  </p>
                  {entry.payload.relationship ? (
                    <p className="muted">{String(entry.payload.relationship)}</p>
                  ) : null}
                  {entry.payload.notify_sms === true ? (
                    <span className="badge">
                      {t("patient.entries.contactSmsEnabled")}
                    </span>
                  ) : null}
                </div>
              ) : (
                <pre className="payload">{JSON.stringify(entry.payload, null, 2)}</pre>
              )}
              <p className="muted">
                {formatDate(entry.updated_at, i18n.language)}
              </p>
              <div className="row">
                <button
                  type="button"
                  className="secondary"
                  onClick={() => edit(entry)}
                >
                  {t("common.edit")}
                </button>
                <button
                  type="button"
                  className="danger"
                  onClick={() => void remove(entry)}
                >
                  {t("common.delete")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
