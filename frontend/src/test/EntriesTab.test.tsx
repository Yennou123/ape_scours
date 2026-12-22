import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import EntriesTab from "../pages/patient/EntriesTab";
import {
  jsonResponse,
  mockRoutes,
  readBody,
  setupBrowserMocks,
} from "./helpers";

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

describe("patient medical entries tab", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("distinguishes declared, validated and emergency entries", async () => {
    const entries: Entry[] = [
      {
        uid: "entry-declared",
        entry_type: "allergy",
        payload: { substance: "pollen", gravite: "legere" },
        include_in_emergency: true,
        validation_status: "declared",
        validated_by_name: "",
        validated_hospital_name: "",
        validated_at: null,
        created_at: "2026-12-19T10:00:00Z",
        updated_at: "2026-12-19T10:00:00Z",
      },
      {
        uid: "entry-validated",
        entry_type: "medication",
        payload: { name: "fictitious-medication" },
        include_in_emergency: false,
        validation_status: "validated",
        validated_by_name: "Dr Fictif",
        validated_hospital_name: "Hopital Fictif",
        validated_at: "2026-12-20T10:00:00Z",
        created_at: "2026-12-20T10:00:00Z",
        updated_at: "2026-12-20T10:00:00Z",
      },
    ];
    mockRoutes({
      "/api/patient/entries/": () => jsonResponse(200, entries),
    });

    render(<EntriesTab />);

    expect(
      await screen.findByText(i18n.t("entryValidation.declared")),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        i18n.t("entryValidation.validatedBy", {
          name: "Dr Fictif",
          hospital: "Hopital Fictif",
        }),
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(i18n.t("patient.entries.emergencyBadge")),
    ).toBeInTheDocument();
  });

  it("refuses invalid JSON without calling the API", async () => {
    const fetchMock = mockRoutes({
      "/api/patient/entries/": () => jsonResponse(200, []),
    });

    render(<EntriesTab />);
    await screen.findByText(i18n.t("patient.entries.empty"));

    fireEvent.change(
      screen.getByRole("textbox", { name: /Contenu \(JSON\)/ }),
      { target: { value: "not-json" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("common.save") }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      i18n.t("patient.entries.invalidJson"),
    );
    const posts = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(posts).toHaveLength(0);
  });

  it("creates an emergency-listed entry and reloads the list", async () => {
    let entries: Entry[] = [];
    const fetchMock = mockRoutes({
      "/api/patient/entries/": (init) => {
        if (init?.method === "POST") {
          const body = readBody(init);
          const created: Entry = {
            uid: "entry-new",
            entry_type: String(body.entry_type),
            payload: body.payload as Record<string, unknown>,
            include_in_emergency: Boolean(body.include_in_emergency),
            validation_status: "declared",
            validated_by_name: "",
            validated_hospital_name: "",
            validated_at: null,
            created_at: "2026-12-20T10:00:00Z",
            updated_at: "2026-12-20T10:00:00Z",
          };
          entries = [created, ...entries];
          return jsonResponse(201, created);
        }
        return jsonResponse(200, entries);
      },
    });

    render(<EntriesTab />);
    await screen.findByText(i18n.t("patient.entries.empty"));

    fireEvent.change(
      screen.getByRole("textbox", { name: /Contenu \(JSON\)/ }),
      { target: { value: '{"substance": "pollen", "gravite": "legere"}' } },
    );
    fireEvent.click(
      screen.getByLabelText(i18n.t("patient.entries.inEmergency")),
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("common.save") }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.entries.saved"),
    );
    expect(
      await screen.findByText(i18n.t("patient.entries.emergencyBadge")),
    ).toBeInTheDocument();

    const post = fetchMock.mock.calls.find(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(post).toBeDefined();
    expect(readBody(post?.[1] as RequestInit)).toEqual({
      entry_type: "allergy",
      payload: { substance: "pollen", gravite: "legere" },
      include_in_emergency: true,
    });
  });

  it("creates a structured emergency contact with its SMS preference", async () => {
    let entries: Entry[] = [];
    const fetchMock = mockRoutes({
      "/api/patient/entries/": (init) => {
        if (init?.method === "POST") {
          const body = readBody(init);
          const created: Entry = {
            uid: "entry-contact",
            entry_type: "emergency_contact",
            payload: body.payload as Record<string, unknown>,
            include_in_emergency: Boolean(body.include_in_emergency),
            validation_status: "declared",
            validated_by_name: "",
            validated_hospital_name: "",
            validated_at: null,
            created_at: "2026-12-20T10:00:00Z",
            updated_at: "2026-12-20T10:00:00Z",
          };
          entries = [created, ...entries];
          return jsonResponse(201, created);
        }
        return jsonResponse(200, entries);
      },
    });

    render(<EntriesTab />);
    await screen.findByText(i18n.t("patient.entries.empty"));

    fireEvent.change(screen.getByLabelText(i18n.t("patient.entries.type")), {
      target: { value: "emergency_contact" },
    });
    expect(
      screen.queryByLabelText(new RegExp(i18n.t("patient.entries.payload"))),
    ).not.toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText(i18n.t("patient.entries.contactName")),
      { target: { value: "Contact Fictif" } },
    );
    fireEvent.change(screen.getByPlaceholderText("+212600000000"), {
      target: { value: "+212612345678" },
    });
    fireEvent.change(
      screen.getByLabelText(i18n.t("patient.entries.contactRelationship")),
      { target: { value: "voisin" } },
    );
    fireEvent.click(
      screen.getByLabelText(i18n.t("patient.entries.contactNotifySms")),
    );
    fireEvent.click(
      screen.getByLabelText(i18n.t("patient.entries.inEmergency")),
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("common.save") }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.entries.saved"),
    );
    expect(
      await screen.findByText(i18n.t("patient.entries.contactSmsEnabled")),
    ).toBeInTheDocument();

    const post = fetchMock.mock.calls.find(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(readBody(post?.[1] as RequestInit)).toEqual({
      entry_type: "emergency_contact",
      payload: {
        name: "Contact Fictif",
        phone: "+212612345678",
        relationship: "voisin",
        notify_sms: true,
      },
      include_in_emergency: true,
    });
  });

  it("requires a name and phone for an emergency contact", async () => {
    const fetchMock = mockRoutes({
      "/api/patient/entries/": () => jsonResponse(200, []),
    });

    render(<EntriesTab />);
    await screen.findByText(i18n.t("patient.entries.empty"));

    fireEvent.change(screen.getByLabelText(i18n.t("patient.entries.type")), {
      target: { value: "emergency_contact" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("common.save") }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      i18n.t("patient.entries.contactRequired"),
    );
    const posts = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(posts).toHaveLength(0);
  });
});
