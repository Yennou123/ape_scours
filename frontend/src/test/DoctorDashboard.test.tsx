import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import { AuthContext, type AuthValue } from "../auth/context";
import i18n from "../i18n";
import DoctorDashboard from "../pages/doctor/DoctorDashboard";
import {
  fileResponse,
  jsonResponse,
  mockRoutes,
  readBody,
  setupBrowserMocks,
} from "./helpers";

const ME = {
  username: "fictitious-doctor",
  role: "doctor" as const,
  totp_confirmed: true,
};

interface Entry {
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

function renderDashboard() {
  const auth: AuthValue = {
    me: ME,
    loading: false,
    refresh: async () => ME,
    logout: async () => {},
  };
  return render(
    <AuthContext.Provider value={auth}>
      <DoctorDashboard />
    </AuthContext.Provider>,
  );
}

describe("doctor dashboard", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("shows shared entries and documents and adds a validated entry", async () => {
    let entries: Entry[] = [
      {
        uid: "entry-validated",
        entry_type: "condition",
        payload: { label: "fictitious condition" },
        include_in_emergency: true,
        validation_status: "validated",
        validated_by_name: "Dr Fictif",
        validated_hospital_name: "Hopital Fictif",
        validated_at: "2026-12-19T10:00:00Z",
        created_at: "2026-12-19T10:00:00Z",
        updated_at: "2026-12-19T10:00:00Z",
      },
    ];
    const fetchMock = mockRoutes({
      "/api/doctor/shares/redeem/": () =>
        jsonResponse(200, {
          patient: 7,
          scope: "read_write",
          expires_at: "2026-12-20T12:00:00Z",
          allows_write: true,
        }),
      "/api/doctor/patients/7/entries/": (init) => {
        if (init?.method === "POST") {
          const body = readBody(init);
          const created: Entry = {
            uid: "entry-new",
            entry_type: String(body.entry_type),
            payload: body.payload as Record<string, unknown>,
            include_in_emergency: false,
            validation_status: "validated",
            validated_by_name: "Dr Fictif",
            validated_hospital_name: "Hopital Fictif",
            validated_at: "2026-12-20T10:00:00Z",
            created_at: "2026-12-20T10:00:00Z",
            updated_at: "2026-12-20T10:00:00Z",
          };
          entries = [created, ...entries];
          return jsonResponse(201, created);
        }
        return jsonResponse(200, entries);
      },
      "/api/doctor/patients/7/documents/": () =>
        jsonResponse(200, [
          {
            uid: "doc-1",
            name: "compte-rendu.pdf",
            mime: "application/pdf",
            size: 2048,
            created_at: "2026-12-19T10:00:00Z",
          },
        ]),
      "/api/doctor/patients/7/documents/doc-1/": () =>
        fileResponse("fictitious-pdf", {
          "Content-Type": "application/pdf",
          "Content-Disposition": 'attachment; filename="compte-rendu.pdf"',
        }),
    });

    renderDashboard();
    expect(
      await screen.findByRole("heading", {
        name: i18n.t("dashboard.welcome", { username: ME.username }),
      }),
    ).toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText(i18n.t("doctor.share.code")),
      { target: { value: "FICTIF-SHARE-CODE" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.redeem") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("doctor.share.redeemed"),
    );
    expect(
      screen.getByText(i18n.t("doctor.share.readWriteNote")),
    ).toBeInTheDocument();
    expect(
      screen.getByText(i18n.t("doctor.share.addEntryTitle")),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.viewFile") }),
    );
    expect(
      await screen.findByText(
        i18n.t("entryValidation.validatedBy", {
          name: "Dr Fictif",
          hospital: "Hopital Fictif",
        }),
      ),
    ).toBeInTheDocument();

    fireEvent.change(
      screen.getByRole("textbox", { name: /Contenu \(JSON\)/ }),
      { target: { value: '{"substance": "pollen", "gravite": "legere"}' } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.addEntry") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("doctor.share.entryAdded"),
    );
    await waitFor(() =>
      expect(
        screen.getAllByText(
          i18n.t("entryValidation.validatedBy", {
            name: "Dr Fictif",
            hospital: "Hopital Fictif",
          }),
        ).length,
      ).toBeGreaterThanOrEqual(2),
    );
    const entryPost = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input) === "/api/doctor/patients/7/entries/" &&
        (init as RequestInit | undefined)?.method === "POST",
    );
    expect(readBody(entryPost?.[1] as RequestInit)).toEqual({
      entry_type: "allergy",
      payload: { substance: "pollen", gravite: "legere" },
    });

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.viewDocuments") }),
    );
    expect(await screen.findByText("compte-rendu.pdf")).toBeInTheDocument();
    expect(screen.getByText("application/pdf")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.documents.download") }),
    );
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input]) => String(input) === "/api/doctor/patients/7/documents/doc-1/",
        ),
      ).toBe(true),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("hides the validated entry form for a read-only share", async () => {
    mockRoutes({
      "/api/doctor/shares/redeem/": () =>
        jsonResponse(200, {
          patient: 8,
          scope: "read",
          expires_at: "2026-12-20T12:00:00Z",
          allows_write: false,
        }),
      "/api/doctor/patients/8/documents/": () => jsonResponse(200, []),
    });

    renderDashboard();
    await screen.findByRole("heading", {
      name: i18n.t("dashboard.welcome", { username: ME.username }),
    });

    fireEvent.change(
      screen.getByLabelText(i18n.t("doctor.share.code")),
      { target: { value: "FICTIF-READ-ONLY" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.redeem") }),
    );

    expect(await screen.findByText(i18n.t("doctor.share.readOnlyNote"))).toBeInTheDocument();
    expect(
      screen.queryByText(i18n.t("doctor.share.addEntryTitle")),
    ).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.viewDocuments") }),
    );
    expect(
      await screen.findByText(i18n.t("doctor.share.noDocuments")),
    ).toBeInTheDocument();
  });
});
