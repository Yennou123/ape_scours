import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { useAuth } from "../../auth/context";
import { formatDate } from "../../utils/format";

interface Hospital {
  id: number;
  name: string;
  status: "pending" | "active" | "suspended";
  emergency_access_alert_threshold: number;
  created_at: string;
}

interface RecoveryRequest {
  id: number;
  reference: string;
  status: string;
  user_id: number;
  username: string;
  requested_at: string;
  eligible_at: string;
  decided_at: string | null;
  decided_by: number | null;
  decision_note: string;
  completed_at: string | null;
}

interface AuditEntry {
  id: number;
  created_at: string;
  actor_id: number | null;
  actor_role: string;
  action: string;
  target_type: string;
  target_id: string;
}

interface AuditPage {
  next: string | null;
  previous: string | null;
  results: AuditEntry[];
}

interface DeletionRequest {
  id: number;
  reference: string;
  status: "pending" | "approved" | "rejected" | "completed";
  reason: string;
  user_id: number | null;
  username: string | null;
  email: string | null;
  requested_at: string;
  decided_at: string | null;
  decided_by: number | null;
  decision_note: string;
  completed_at: string | null;
}

interface Stats {
  window_days: number;
  users: Record<string, number>;
  patient_profiles: number;
  hospitals: Record<string, number>;
  emergency_accesses: number;
  active_shares: number;
  audit_entries: number;
}

const ROLES = ["patient", "doctor", "hospital_admin", "super_admin"] as const;
const HOSPITAL_STATUSES = ["pending", "active", "suspended"] as const;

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

export default function SuperAdminDashboard() {
  const { t, i18n } = useTranslation();
  const { me } = useAuth();
  const [tab, setTab] = useState<
    "hospitals" | "recovery" | "deletions" | "audit" | "stats"
  >("hospitals");

  const [hospitals, setHospitals] = useState<Hospital[]>([]);
  const [hospitalName, setHospitalName] = useState("");
  const [adminTarget, setAdminTarget] = useState<number | null>(null);
  const [adminUsername, setAdminUsername] = useState("");
  const [adminEmail, setAdminEmail] = useState("");
  const [activationCode, setActivationCode] = useState<string | null>(null);

  const [requests, setRequests] = useState<RecoveryRequest[]>([]);
  const [notes, setNotes] = useState<Record<number, string>>({});

  const [deletions, setDeletions] = useState<DeletionRequest[]>([]);
  const [deletionNotes, setDeletionNotes] = useState<Record<number, string>>({});

  const [audit, setAudit] = useState<AuditPage | null>(null);
  const [actionFilter, setActionFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [verifyResult, setVerifyResult] = useState<{
    valid: boolean;
    breach: { entry_id: number; reason: string } | null;
  } | null>(null);

  const [stats, setStats] = useState<Stats | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadHospitals = useCallback(async () => {
    try {
      setHospitals(await api<Hospital[]>("/api/hospitals/"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  const loadRecovery = useCallback(async () => {
    try {
      const data = await api<{ requests: RecoveryRequest[] }>(
        "/api/auth/recovery/requests/",
      );
      setRequests(data.requests);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  const loadDeletions = useCallback(async () => {
    try {
      const data = await api<{ requests: DeletionRequest[] }>(
        "/api/super/deletion-requests/",
      );
      setDeletions(data.requests);
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  const loadAudit = useCallback(
    async (
      path = "/api/super/audit/",
      filters: { action?: string; role?: string } = {},
    ) => {
      try {
        let target = path;
        if (path === "/api/super/audit/") {
          const params = new URLSearchParams();
          if (filters.action) {
            params.set("action", filters.action);
          }
          if (filters.role) {
            params.set("actor_role", filters.role);
          }
          const query = params.toString();
          target = query ? `${path}?${query}` : path;
        }
        setAudit(await api<AuditPage>(target));
      } catch (caught) {
        setError(errorMessage(caught, t));
      }
    },
    [t],
  );

  const loadStats = useCallback(async () => {
    try {
      setStats(await api<Stats>("/api/super/stats/"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    if (tab === "hospitals") {
      void loadHospitals();
    } else if (tab === "recovery") {
      void loadRecovery();
    } else if (tab === "deletions") {
      void loadDeletions();
    } else if (tab === "audit") {
      void loadAudit();
    } else {
      void loadStats();
    }
  }, [tab, loadHospitals, loadRecovery, loadDeletions, loadAudit, loadStats]);

  const clear = () => {
    setError(null);
    setMessage(null);
  };

  const createHospital = async (event: FormEvent) => {
    event.preventDefault();
    clear();
    try {
      await api("/api/hospitals/", { method: "POST", body: { name: hospitalName } });
      setHospitalName("");
      setMessage(t("sadmin.hospitals.created"));
      await loadHospitals();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const setStatus = async (hospital: Hospital, status: string) => {
    clear();
    try {
      await api(`/api/hospitals/${hospital.id}/status/`, {
        method: "PATCH",
        body: { status },
      });
      await loadHospitals();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const createAdmin = async (event: FormEvent) => {
    event.preventDefault();
    if (adminTarget === null) {
      return;
    }
    clear();
    setActivationCode(null);
    try {
      const data = await api<{ activation_code: string }>(
        `/api/hospitals/${adminTarget}/admin/`,
        { method: "POST", body: { username: adminUsername, email: adminEmail } },
      );
      setActivationCode(data.activation_code);
      setAdminUsername("");
      setAdminEmail("");
      setMessage(t("sadmin.hospitals.adminCreated"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const decide = async (request: RecoveryRequest, approve: boolean) => {
    clear();
    try {
      await api(`/api/auth/recovery/requests/${request.id}/decision/`, {
        method: "POST",
        body: { approve, note: notes[request.id] ?? "" },
      });
      setMessage(t("sadmin.recovery.decided"));
      await loadRecovery();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const decideDeletion = async (request: DeletionRequest, approve: boolean) => {
    clear();
    try {
      await api(`/api/super/deletion-requests/${request.id}/decision/`, {
        method: "POST",
        body: { approve, note: deletionNotes[request.id] ?? "" },
      });
      setMessage(t("sadmin.deletions.decided"));
      await loadDeletions();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const executeDeletion = async (request: DeletionRequest) => {
    if (!window.confirm(t("sadmin.deletions.executeConfirm"))) {
      return;
    }
    clear();
    try {
      await api(`/api/super/deletion-requests/${request.id}/execute/`, {
        method: "POST",
      });
      setMessage(t("sadmin.deletions.executed"));
      await loadDeletions();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const verifyChain = async () => {
    clear();
    setVerifyResult(null);
    try {
      setVerifyResult(
        await api<{ valid: boolean; breach: { entry_id: number; reason: string } | null }>(
          "/api/super/audit/verify/",
        ),
      );
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const applyFilters = (event: FormEvent) => {
    event.preventDefault();
    clear();
    void loadAudit("/api/super/audit/", { action: actionFilter, role: roleFilter });
  };

  const nextPath = relativePath(audit?.next ?? null);
  const previousPath = relativePath(audit?.previous ?? null);

  return (
    <div>
      <h1>{t("dashboard.welcome", { username: me?.username ?? "" })}</h1>
      <p className="muted">{t("dashboard.role", { role: t("roles.super_admin") })}</p>
      <div className="tabs" role="tablist">
        {(["hospitals", "recovery", "deletions", "audit", "stats"] as const).map(
          (id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              aria-current={tab === id}
              onClick={() => setTab(id)}
            >
              {id === "hospitals"
                ? t("sadmin.hospitals.title")
                : id === "recovery"
                  ? t("sadmin.recovery.title")
                  : id === "deletions"
                    ? t("sadmin.deletions.title")
                    : id === "audit"
                      ? t("sadmin.audit.title")
                      : t("sadmin.stats.title")}
            </button>
          ),
        )}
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

      {tab === "hospitals" ? (
        <section className="stack">
          {activationCode ? (
            <div className="card">
              <p>{t("sadmin.hospitals.adminCreated")}</p>
              <p className="mono" style={{ fontSize: "1.3rem", fontWeight: 700 }}>
                {activationCode}
              </p>
            </div>
          ) : null}
          <form className="card" onSubmit={(event) => void createHospital(event)}>
            <h2>{t("sadmin.hospitals.create")}</h2>
            <label>
              <span>{t("sadmin.hospitals.name")}</span>
              <input
                value={hospitalName}
                onChange={(event) => setHospitalName(event.target.value)}
                required
              />
            </label>
            <button type="submit">{t("sadmin.hospitals.create")}</button>
          </form>
          {hospitals.length === 0 ? (
            <p className="muted">{t("sadmin.hospitals.empty")}</p>
          ) : (
            <ul className="list">
              {hospitals.map((hospital) => (
                <li key={hospital.id}>
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <strong>{hospital.name}</strong>
                    <span className="badge">
                      {t(`sadmin.hospitals.statuses.${hospital.status}`)}
                    </span>
                  </div>
                  <p className="muted">
                    {formatDate(hospital.created_at, i18n.language)}
                  </p>
                  <div className="row">
                    {hospital.status !== "active" ? (
                      <button
                        type="button"
                        onClick={() => void setStatus(hospital, "active")}
                      >
                        {t("sadmin.hospitals.activate")}
                      </button>
                    ) : null}
                    {hospital.status !== "suspended" ? (
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => void setStatus(hospital, "suspended")}
                      >
                        {t("sadmin.hospitals.suspend")}
                      </button>
                    ) : null}
                    {hospital.status === "active" ? (
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => {
                          clear();
                          setAdminTarget(hospital.id);
                        }}
                      >
                        {t("sadmin.hospitals.createAdmin")}
                      </button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {adminTarget !== null ? (
            <form className="card" onSubmit={(event) => void createAdmin(event)}>
              <h2>{t("sadmin.hospitals.createAdmin")}</h2>
              <label>
                <span>{t("sadmin.hospitals.adminUsername")}</span>
                <input
                  value={adminUsername}
                  onChange={(event) => setAdminUsername(event.target.value)}
                  required
                />
              </label>
              <label>
                <span>{t("sadmin.hospitals.adminEmail")}</span>
                <input
                  type="email"
                  value={adminEmail}
                  onChange={(event) => setAdminEmail(event.target.value)}
                />
              </label>
              <div className="row">
                <button type="submit">{t("sadmin.hospitals.createAdmin")}</button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setAdminTarget(null)}
                >
                  {t("common.cancel")}
                </button>
              </div>
            </form>
          ) : null}
        </section>
      ) : null}

      {tab === "recovery" ? (
        <section className="stack">
          <h2>{t("sadmin.recovery.title")}</h2>
          {requests.length === 0 ? (
            <p className="muted">{t("sadmin.recovery.empty")}</p>
          ) : (
            <ul className="list">
              {requests.map((request) => (
                <li key={request.id}>
                  <p className="mono">{request.reference}</p>
                  <p>
                    <strong>{t("sadmin.recovery.user")}:</strong> {request.username}
                  </p>
                  <p className="muted">
                    {t("sadmin.recovery.requested")}{" "}
                    {formatDate(request.requested_at, i18n.language)} ·{" "}
                    {t("sadmin.recovery.eligible")}{" "}
                    {formatDate(request.eligible_at, i18n.language)}
                  </p>
                  {request.status === "pending" ? (
                    <>
                      <label>
                        <span>{t("sadmin.recovery.note")}</span>
                        <input
                          maxLength={500}
                          value={notes[request.id] ?? ""}
                          onChange={(event) =>
                            setNotes({ ...notes, [request.id]: event.target.value })
                          }
                        />
                      </label>
                      <div className="row">
                        <button
                          type="button"
                          onClick={() => void decide(request, true)}
                        >
                          {t("sadmin.recovery.approve")}
                        </button>
                        <button
                          type="button"
                          className="danger"
                          onClick={() => void decide(request, false)}
                        >
                          {t("sadmin.recovery.reject")}
                        </button>
                      </div>
                    </>
                  ) : (
                    <p>
                      <span className="badge">
                        {t("patient.deletion.status.approved")}
                      </span>
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {tab === "deletions" ? (
        <section className="stack">
          <h2>{t("sadmin.deletions.title")}</h2>
          {deletions.length === 0 ? (
            <p className="muted">{t("sadmin.deletions.empty")}</p>
          ) : (
            <ul className="list">
              {deletions.map((request) => (
                <li key={request.id}>
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <span className="mono">{request.reference}</span>
                    <span className="badge">
                      {t(`patient.deletion.status.${request.status}`)}
                    </span>
                  </div>
                  <p>
                    <strong>{t("sadmin.deletions.applicant")}:</strong>{" "}
                    {request.username ?? "—"}
                    {request.email ? ` (${request.email})` : ""}
                  </p>
                  {request.reason ? (
                    <p>
                      <strong>{t("sadmin.deletions.reason")}:</strong> {request.reason}
                    </p>
                  ) : null}
                  <p className="muted">
                    {t("sadmin.deletions.requested")}{" "}
                    {formatDate(request.requested_at, i18n.language)}
                  </p>
                  {request.status === "pending" ? (
                    <>
                      <label>
                        <span>{t("sadmin.deletions.note")}</span>
                        <input
                          maxLength={500}
                          value={deletionNotes[request.id] ?? ""}
                          onChange={(event) =>
                            setDeletionNotes({
                              ...deletionNotes,
                              [request.id]: event.target.value,
                            })
                          }
                        />
                      </label>
                      <div className="row">
                        <button
                          type="button"
                          onClick={() => void decideDeletion(request, true)}
                        >
                          {t("sadmin.deletions.approve")}
                        </button>
                        <button
                          type="button"
                          className="danger"
                          onClick={() => void decideDeletion(request, false)}
                        >
                          {t("sadmin.deletions.reject")}
                        </button>
                      </div>
                    </>
                  ) : null}
                  {request.status === "approved" ? (
                    <div className="row">
                      <button
                        type="button"
                        className="danger"
                        onClick={() => void executeDeletion(request)}
                      >
                        {t("sadmin.deletions.execute")}
                      </button>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {tab === "audit" ? (
        <section className="stack">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>{t("sadmin.audit.title")}</h2>
            <button type="button" className="secondary" onClick={() => void verifyChain()}>
              {t("sadmin.audit.verify")}
            </button>
          </div>
          {verifyResult ? (
            <div
              className={`banner ${verifyResult.valid ? "notice" : "error"}`}
              role="status"
            >
              {verifyResult.valid
                ? t("sadmin.audit.verifiedOk")
                : t("sadmin.audit.verifiedBreach", {
                    id: verifyResult.breach?.entry_id,
                    reason: verifyResult.breach?.reason,
                  })}
            </div>
          ) : null}
          <form className="card row" onSubmit={applyFilters}>
            <label style={{ flex: "1 1 160px", marginBottom: 0 }}>
              <span>{t("sadmin.audit.actionFilter")}</span>
              <input
                value={actionFilter}
                onChange={(event) => setActionFilter(event.target.value)}
              />
            </label>
            <label style={{ flex: "1 1 160px", marginBottom: 0 }}>
              <span>{t("sadmin.audit.roleFilter")}</span>
              <select
                value={roleFilter}
                onChange={(event) => setRoleFilter(event.target.value)}
              >
                <option value="">{t("sadmin.audit.allRoles")}</option>
                {ROLES.map((role) => (
                  <option key={role} value={role}>
                    {t(`roles.${role}`)}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit">{t("sadmin.audit.apply")}</button>
          </form>
          {audit && audit.results.length === 0 ? (
            <p className="muted">{t("sadmin.audit.empty")}</p>
          ) : null}
          {audit && audit.results.length > 0 ? (
            <div className="table-wrap card">
              <table>
                <thead>
                  <tr>
                    <th>{t("hadmin.log.date")}</th>
                    <th>{t("hadmin.log.action")}</th>
                    <th>{t("hadmin.log.actor")}</th>
                    <th>{t("hadmin.log.target")}</th>
                  </tr>
                </thead>
                <tbody>
                  {audit.results.map((entry) => (
                    <tr key={entry.id}>
                      <td>{formatDate(entry.created_at, i18n.language)}</td>
                      <td className="mono">{entry.action}</td>
                      <td>
                        {entry.actor_id ?? "—"} ({t(`roles.${entry.actor_role}`)})
                      </td>
                      <td className="mono">
                        {entry.target_type}:{entry.target_id}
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
              onClick={() => previousPath && void loadAudit(previousPath)}
            >
              {t("hadmin.log.prev")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={!nextPath}
              onClick={() => nextPath && void loadAudit(nextPath)}
            >
              {t("hadmin.log.next")}
            </button>
          </div>
        </section>
      ) : null}

      {tab === "stats" ? (
        <section className="stack">
          <h2>{t("sadmin.stats.title")}</h2>
          {stats ? (
            <>
              <div className="card">
                <h3>{t("sadmin.stats.userCounts")}</h3>
                <ul className="list">
                  {ROLES.map((role) => (
                    <li key={role} className="row" style={{ justifyContent: "space-between" }}>
                      <span>{t(`roles.${role}`)}</span>
                      <strong>{stats.users[role] ?? 0}</strong>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="card">
                <h3>{t("sadmin.stats.hospitalCounts")}</h3>
                <ul className="list">
                  {HOSPITAL_STATUSES.map((status) => (
                    <li key={status} className="row" style={{ justifyContent: "space-between" }}>
                      <span>{t(`sadmin.hospitals.statuses.${status}`)}</span>
                      <strong>{stats.hospitals[status] ?? 0}</strong>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="card">
                <ul className="list">
                  <li className="row" style={{ justifyContent: "space-between" }}>
                    <span>{t("sadmin.stats.patients")}</span>
                    <strong>{stats.patient_profiles}</strong>
                  </li>
                  <li className="row" style={{ justifyContent: "space-between" }}>
                    <span>{t("sadmin.stats.emergencyAccesses")}</span>
                    <strong>{stats.emergency_accesses}</strong>
                  </li>
                  <li className="row" style={{ justifyContent: "space-between" }}>
                    <span>{t("sadmin.stats.activeShares")}</span>
                    <strong>{stats.active_shares}</strong>
                  </li>
                  <li className="row" style={{ justifyContent: "space-between" }}>
                    <span>{t("sadmin.stats.auditEntries")}</span>
                    <strong>{stats.audit_entries}</strong>
                  </li>
                </ul>
              </div>
            </>
          ) : (
            <p>{t("common.loading")}</p>
          )}
        </section>
      ) : null}
    </div>
  );
}
