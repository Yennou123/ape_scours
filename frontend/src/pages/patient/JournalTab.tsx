import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { errorMessage } from "../../api/errors";
import { formatDate } from "../../utils/format";

interface JournalEntry {
  created_at: string;
  action: string;
  actor_role: string;
  target_type: string;
  target_id: string;
  category: string;
}

interface JournalPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: JournalEntry[];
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

export default function JournalTab() {
  const { t, i18n } = useTranslation();
  const [page, setPage] = useState<JournalPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (path = "/api/patient/journal/") => {
      setError(null);
      try {
        setPage(await api<JournalPage>(path));
      } catch (caught) {
        setError(errorMessage(caught, t));
      }
    },
    [t],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const nextPath = relativePath(page?.next ?? null);
  const previousPath = relativePath(page?.previous ?? null);

  return (
    <div className="stack">
      <h2>{t("patient.journal.title")}</h2>
      {error ? (
        <div className="banner error" role="alert">
          {error}
        </div>
      ) : null}
      {page && page.results.length === 0 ? (
        <p className="muted">{t("patient.journal.empty")}</p>
      ) : null}
      {page && page.results.length > 0 ? (
        <div className="table-wrap card">
          <table>
            <thead>
              <tr>
                <th>{t("patient.journal.date")}</th>
                <th>{t("patient.journal.category")}</th>
                <th>{t("patient.journal.action")}</th>
                <th>{t("patient.journal.actor")}</th>
              </tr>
            </thead>
            <tbody>
              {page.results.map((entry, index) => (
                <tr key={`${entry.created_at}-${entry.action}-${index}`}>
                  <td>{formatDate(entry.created_at, i18n.language)}</td>
                  <td>{t(`journal.categories.${entry.category}`)}</td>
                  <td className="mono">{entry.action}</td>
                  <td>{t(`roles.${entry.actor_role}`)}</td>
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
          onClick={() => previousPath && void load(previousPath)}
        >
          {t("hadmin.log.prev")}
        </button>
        <button
          type="button"
          className="secondary"
          disabled={!nextPath}
          onClick={() => nextPath && void load(nextPath)}
        >
          {t("hadmin.log.next")}
        </button>
      </div>
    </div>
  );
}
