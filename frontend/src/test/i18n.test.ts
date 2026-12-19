import { describe, expect, it } from "vitest";

import i18n from "../i18n";
import ar from "../locales/ar";
import fr from "../locales/fr";

describe("translations", () => {
  it("provide the same keys in French and Arabic", () => {
    expect(Object.keys(ar).sort()).toEqual(Object.keys(fr).sort());
  });

  it("never leave a visible string empty", () => {
    for (const dictionary of [fr, ar]) {
      for (const [key, value] of Object.entries(dictionary)) {
        expect(value.trim(), key).not.toBe("");
      }
    }
  });

  it("switch the document direction for Arabic and back for French", async () => {
    await i18n.changeLanguage("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.documentElement.lang).toBe("ar");

    await i18n.changeLanguage("fr");
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.documentElement.lang).toBe("fr");
  });
});
