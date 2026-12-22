import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";

import { api } from "../api/client";
import { useAuth } from "../auth/context";
import type { Language } from "../i18n";

export function LanguageSwitch() {
  const { i18n } = useTranslation();
  const { me } = useAuth();

  const change = (language: Language) => {
    void i18n.changeLanguage(language);
    if (me) {
      void api("/api/auth/me/", {
        method: "PATCH",
        body: { language },
      }).catch(() => {
        // Keep the local language even when the preference cannot be stored.
      });
    }
  };

  return (
    <div className="row" role="group" aria-label={i18n.t("common.language")}>
      <button
        type="button"
        aria-pressed={i18n.language === "fr"}
        onClick={() => change("fr")}
      >
        {i18n.t("common.french")}
      </button>
      <button
        type="button"
        aria-pressed={i18n.language === "ar"}
        onClick={() => change("ar")}
      >
        {i18n.t("common.arabic")}
      </button>
    </div>
  );
}

export default function Layout({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const { me, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  return (
    <div className="app-shell">
      <div className="prototype-notice">{t("common.prototypeNotice")}</div>
      <header className="topbar">
        <Link className="brand" to="/">
          {t("common.appName")}
        </Link>
        <div className="actions">
          <LanguageSwitch />
          {me ? (
            <>
              <button type="button" onClick={() => navigate("/security")}>
                {t("security.title")}
              </button>
              <button type="button" onClick={() => void handleLogout()}>
                {t("common.logout")}
              </button>
            </>
          ) : null}
        </div>
      </header>
      <main className="page">{children}</main>
    </div>
  );
}
