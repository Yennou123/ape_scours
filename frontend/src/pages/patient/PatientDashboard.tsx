import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../auth/context";
import CardTab from "./CardTab";
import DocumentsTab from "./DocumentsTab";
import EntriesTab from "./EntriesTab";
import ExportTab from "./ExportTab";
import JournalTab from "./JournalTab";
import PhoneNotificationsTab from "./PhoneNotificationsTab";
import SecretCodeTab from "./SecretCodeTab";
import SharesTab from "./SharesTab";

const TABS = [
  "entries",
  "card",
  "documents",
  "shares",
  "journal",
  "secret",
  "phone",
  "export",
] as const;

type TabId = (typeof TABS)[number];

export default function PatientDashboard() {
  const { t } = useTranslation();
  const { me } = useAuth();
  const [tab, setTab] = useState<TabId>("entries");

  return (
    <div>
      <h1>{t("dashboard.welcome", { username: me?.username ?? "" })}</h1>
      <p className="muted">{t("dashboard.role", { role: t(`roles.${me?.role ?? "patient"}`) })}</p>
      <div className="tabs" role="tablist">
        {TABS.map((id) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-current={tab === id}
            aria-selected={tab === id}
            onClick={() => setTab(id)}
          >
            {t(`patient.tabs.${id}`)}
          </button>
        ))}
      </div>
      {tab === "entries" ? <EntriesTab /> : null}
      {tab === "card" ? <CardTab /> : null}
      {tab === "documents" ? <DocumentsTab /> : null}
      {tab === "shares" ? <SharesTab /> : null}
      {tab === "journal" ? <JournalTab /> : null}
      {tab === "secret" ? <SecretCodeTab /> : null}
      {tab === "phone" ? <PhoneNotificationsTab /> : null}
      {tab === "export" ? <ExportTab /> : null}
    </div>
  );
}
