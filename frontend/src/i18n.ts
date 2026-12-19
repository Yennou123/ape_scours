import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import ar from "./locales/ar";
import fr from "./locales/fr";

export type Language = "fr" | "ar";

const STORAGE_KEY = "ape-scours.lang";

function initialLanguage(): Language {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "fr" || saved === "ar") {
      return saved;
    }
  } catch {
    // Storage can be unavailable in private mode; fall back to French.
  }
  return "fr";
}

function applyDocumentLanguage(language: string): void {
  if (typeof document === "undefined") {
    return;
  }
  document.documentElement.lang = language;
  document.documentElement.dir = language === "ar" ? "rtl" : "ltr";
}

void i18n.use(initReactI18next).init({
  resources: {
    fr: { translation: fr },
    ar: { translation: ar },
  },
  lng: initialLanguage(),
  fallbackLng: "fr",
  supportedLngs: ["fr", "ar"],
  interpolation: { escapeValue: false },
  returnNull: false,
});

applyDocumentLanguage(i18n.language);
i18n.on("languageChanged", (language) => {
  applyDocumentLanguage(language);
  try {
    window.localStorage.setItem(STORAGE_KEY, language);
  } catch {
    // Ignore storage failures.
  }
});

export default i18n;
