import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import CardTab from "../pages/patient/CardTab";
import {
  fileResponse,
  jsonResponse,
  mockRoutes,
  setupBrowserMocks,
} from "./helpers";

vi.mock("qrcode", () => ({
  default: {
    toDataURL: vi.fn(async () => "data:image/png;base64,factice"),
  },
}));

describe("patient emergency card tab", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("downloads the printable PDF card with its filename", async () => {
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
      function record(this: HTMLAnchorElement) {
        downloads.push(this.download);
      },
    );
    const fetchMock = mockRoutes({
      "/api/patient/emergency-card/": () =>
        jsonResponse(200, {
          token: "fictitious-opaque-token",
          created_at: "2026-12-20T10:00:00Z",
          updated_at: "2026-12-20T10:00:00Z",
        }),
      "/api/patient/emergency-card/pdf/": () =>
        fileResponse("%PDF-1.7 fictitious", {
          "Content-Type": "application/pdf",
          "Content-Disposition":
            'attachment; filename="ape-scours-emergency-card.pdf"',
        }),
    });

    render(<CardTab />);
    await screen.findByDisplayValue("fictitious-opaque-token");

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.card.downloadPdf") }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.card.pdfDownloaded"),
    );
    await waitFor(() =>
      expect(downloads).toEqual(["ape-scours-emergency-card.pdf"]),
    );
    const paths = fetchMock.mock.calls.map(([input]) => String(input));
    expect(paths).toContain("/api/patient/emergency-card/pdf/");
  });

  it("shows a generic error when the card PDF download fails", async () => {
    mockRoutes({
      "/api/patient/emergency-card/": () =>
        jsonResponse(200, {
          token: "fictitious-opaque-token",
          created_at: "2026-12-20T10:00:00Z",
          updated_at: "2026-12-20T10:00:00Z",
        }),
      "/api/patient/emergency-card/pdf/": () =>
        jsonResponse(503, { detail: i18n.t("errors.generic") }),
    });

    render(<CardTab />);
    await screen.findByDisplayValue("fictitious-opaque-token");

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.card.downloadPdf") }),
    );

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});
