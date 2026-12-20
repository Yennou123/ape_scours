import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import ExportTab from "../pages/patient/ExportTab";
import {
  fileResponse,
  jsonResponse,
  mockRoutes,
  readBody,
  setupBrowserMocks,
} from "./helpers";

describe("patient export and deletion tab", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("downloads JSON and PDF exports with their filenames", async () => {
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
      function record(this: HTMLAnchorElement) {
        downloads.push(this.download);
      },
    );
    const fetchMock = mockRoutes({
      "/api/patient/account-deletion/": () => jsonResponse(200, { request: null }),
      "/api/patient/export/": () =>
        fileResponse('{"fictitious": true}', {
          "Content-Type": "application/json",
          "Content-Disposition": 'attachment; filename="dossier.json"',
        }),
      "/api/patient/export/pdf/": () =>
        fileResponse("%PDF-1.7 fictitious", {
          "Content-Type": "application/pdf",
          "Content-Disposition": "attachment; filename*=UTF-8''dossier%20fictif.pdf",
        }),
    });

    render(<ExportTab />);
    await screen.findByText(i18n.t("patient.deletion.none"));

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.export.pdfButton") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.export.audited"),
    );
    await waitFor(() => expect(downloads).toEqual(["dossier fictif.pdf"]));

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.export.button") }),
    );
    await waitFor(() =>
      expect(downloads).toEqual(["dossier fictif.pdf", "dossier.json"]),
    );
    const paths = fetchMock.mock.calls.map(([input]) => String(input));
    expect(paths).toContain("/api/patient/export/pdf/");
    expect(paths).toContain("/api/patient/export/");
  });

  it("files a deletion request and shows its reference", async () => {
    const fetchMock = mockRoutes({
      "/api/patient/account-deletion/": (init) => {
        if (init?.method === "POST") {
          return jsonResponse(201, {
            request: {
              id: 3,
              reference: "DEL-FICTIF-01",
              status: "pending",
              reason: "fictitious reason",
              requested_at: "2026-12-20T10:00:00Z",
              decided_at: null,
              completed_at: null,
            },
          });
        }
        return jsonResponse(200, { request: null });
      },
    });

    render(<ExportTab />);
    await screen.findByText(i18n.t("patient.deletion.none"));

    fireEvent.change(
      screen.getByRole("textbox", { name: i18n.t("patient.deletion.reason") }),
      { target: { value: "fictitious reason" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.deletion.submit") }),
    );

    expect(await screen.findByText(/DEL-FICTIF-01/)).toBeInTheDocument();
    expect(
      screen.getByText(i18n.t("patient.deletion.status.pending")),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      i18n.t("patient.deletion.filed"),
    );

    const post = fetchMock.mock.calls.find(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(post).toBeDefined();
    expect(readBody(post?.[1] as RequestInit)).toEqual({ reason: "fictitious reason" });
  });
});
