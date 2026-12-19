import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, downloadFile } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { useAuth } from "../../auth/context";
import { formatDate } from "../../utils/format";

interface Doctor {
  id: number;
  username: string;
  email: string;
  is_active: boolean;
  created_at: string;
}

interface AccessEntry {
  id: number;
  created_at: string;
  actor_id: number | null;
  actor_role: string;
  action: string;
  target_type: string;
  target_id: string;
}

interface AccessPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: AccessEntry[];
}

interface Alerts {
  threshold: number;
  window_hours: number;
  alerts: { doctor_id: number; username: string; count: number }[];
}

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

export default function HospitalAdminDashboard() {
  const { t, i18n } = useTranslation();
  const { me } = useAuth();
  const [tab, setTab] = useState<"doctors" | "log" | "alerts">("doctors");

  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [activationCode, setActivationCode] = useState<string | null>(null);

  const [log, setLog] = useState<AccessPage | null>(null);

  const [alerts, setAlerts] = useState<Alerts | null>(null);
  const [threshold, setThreshold] = useState("5");

  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDoctors = useCallback(async () => {
    try {
      setDoctors(await api<Doctor[]>("/api/hospital/doctors/"));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  const loadLog = useCallback(
    async (path = "/api/hospital/access-log/") => {
      try {
        setLog(await api<AccessPage>(path));
      } catch (caught) {
        setError(errorMessage(caught, t));
      }
    },
    [t],
  );

  const loadAlerts = useCallback(async () => {
    try {
      const data = await api<Alerts>("/api/hospital/emergency-alerts/");
      setAlerts(data);
      setThreshold(String(data.threshold));
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  }, [t]);

  useEffect(() => {
    if (tab === "doctors") {
      void loadDoctors();
    } else if (tab === "log") {
      void loadLog();
    } else {
      void loadAlerts();
    }
  }, [tab, loadDoctors, loadLog, loadAlerts]);

  const createDoctor = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setActivationCode(null);
    try {
      const data = await api<{ doctor: Doctor; activation_code: string }>(
        "/api/hospital/doctors/",
        { method: "POST", body: { username, email } },
      );
      setActivationCode(data.activation_code);
      setUsername("");
      setEmail("");
      setMessage(t("hadmin.doctors.created"));
      await loadDoctors();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const deactivate = async (doctor: Doctor) => {
    if (!window.confirm(t("hadmin.doctors.deactivateConfirm"))) {
      return;
    }
    setError(null);
    setMessage(null);
    try {
      await api(`/api/hospital/doctors/${doctor.id}/deactivate/`, { method: "POST" });
      setMessage(t("hadmin.doctors.deactivated"));
      await loadDoctors();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const exportCsv = async () => {
    setError(null);
    try {
      await downloadFile("/api/hospital/access-log/?export=csv", "access-log.csv");
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const saveThreshold = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await api("/api/hospital/emergency-threshold/", {
        method: "PATCH",
        body: { threshold: Number(threshold) },
      });
      setMessage(t("hadmin.alerts.saved"));
      await loadAlerts();
    } catch (caught) {
      setError(errorMessage(caught, t));
    }
  };

  const nextPath = relativePath(log?.next ?? null);
  const previousPath = relativePath(log?.previous ?? null);

  return (
    <div>
      <h1>{t("dashboard.welcome", { username: me?.username ?? "" })}</h1>
      <p className="muted">
        {t("dashboard.role", { role: t("roles.hospital_admin") })}
      </p>
      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "doctors"}
          aria-current={tab === "doctors"}
          onClick={() => setTab("doctors")}
        >
          {t("hadmin.doctors.title")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "log"}
          aria-current={tab === "log"}
          onClick={() => setTab("log")}
        >
          {t("hadmin.log.title")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "alerts"}
          aria-current={tab === "alerts"}
          onClick={() => setTab("alerts")}
        >
          {t("hadmin.alerts.title")}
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

      {tab === "doctors" ? (
        <section className="stack">
          {activationCode ? (
            <div className="card">
              <p>{t("hadmin.doctors.activationCodeOnce")}</p>
              <p className="mono" style={{ fontSize: "1.3rem", fontWeight: 700 }}>
                {activationCode}
              </p>
            </div>
          ) : null}
          <form className="card" onSubmit={(event) => void createDoctor(event)}>
            <h2>{t("hadmin.doctors.create")}</h2>
            <label>
              <span>{t("hadmin.doctors.username")}</span>
              <input
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                required
              />
            </label>
            <label>
              <span>{t("hadmin.doctors.email")}</span>
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
            </label>
            <button type="submit">{t("hadmin.doctors.create")}</button>
          </form>
          {doctors.length === 0 ? (
            <p className="muted">{t("hadmin.doctors.empty")}</p>
          ) : (
            <ul className="list">
              {doctors.map((doctor) => (
                <li key={doctor.id}>
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <strong className="mono">{doctor.username}</strong>
                    <span className={`badge ${doctor.is_active ? "" : "danger"}`}>
                      {doctor.is_active
                        ? t("hadmin.doctors.active")
                        : t("hadmin.doctors.inactive")}
                    </span>
                  </div>
                  <p className="muted">
                    {doctor.email || "—"} · {formatDate(doctor.created_at, i18n.language)}
                  </p>
                  {doctor.is_active ? (
                    <button
                      type="button"
                      className="danger"
                      onClick={() => void deactivate(doctor)}
                    >
                      {t("hadmin.doctors.deactivate")}
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {tab === "log" ? (
        <section className="stack">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>{t("hadmin.log.title")}</h2>
            <button type="button" className="secondary" onClick={() => void exportCsv()}>
              {t("hadmin.log.export")}
            </button>
          </div>
          {log && log.results.length === 0 ? (
            <p className="muted">{t("hadmin.log.empty")}</p>
          ) : null}
          {log && log.results.length > 0 ? (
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
                  {log.results.map((entry) => (
                    <tr key={entry.id}>
                      <td>{formatDate(entry.created_at, i18n.language)}</td>
                      <td className="mono">{entry.action}</td>
                      <td>{entry.actor_id ?? "—"}</td>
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
              onClick={() => previousPath && void loadLog(previousPath)}
            >
              {t("hadmin.log.prev")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={!nextPath}
              onClick={() => nextPath && void loadLog(nextPath)}
            >
              {t("hadmin.log.next")}
            </button>
          </div>
        </section>
      ) : null}

      {tab === "alerts" ? (
        <section className="stack">
          <h2>{t("hadmin.alerts.title")}</h2>
          {alerts ? (
            <p className="muted">
              {t("hadmin.alerts.description", { hours: alerts.window_hours })}
            </p>
          ) : null}
          <form className="card" onSubmit={(event) => void saveThreshold(event)}>
            <label>
              <span>{t("hadmin.alerts.threshold")}</span>
              <input
                type="number"
                min={1}
                max={100}
                value={threshold}
                onChange={(event) => setThreshold(event.target.value)}
                required
              />
            </label>
            <button type="submit">{t("hadmin.alerts.save")}</button>
          </form>
          {alerts && alerts.alerts.length === 0 ? (
            <p className="muted">{t("hadmin.alerts.empty")}</p>
          ) : null}
          {alerts && alerts.alerts.length > 0 ? (
            <div className="table-wrap card">
              <table>
                <thead>
                  <tr>
                    <th>{t("hadmin.alerts.doctor")}</th>
                    <th>{t("hadmin.alerts.count")}</th>
                  </tr>
                </thead>
                <tbody>
                  {alerts.alerts.map((alert) => (
                    <tr key={alert.doctor_id}>
                      <td className="mono">{alert.username}</td>
                      <td>{alert.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
