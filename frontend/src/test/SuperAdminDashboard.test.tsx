import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import { AuthContext, type AuthValue } from "../auth/context";
import i18n from "../i18n";
import SuperAdminDashboard from "../pages/super-admin/SuperAdminDashboard";
import { jsonResponse, mockRoutes, readBody, setupBrowserMocks } from "./helpers";

const ME = {
  username: "fictitious-super-admin",
  role: "super_admin" as const,
  totp_confirmed: true,
};

interface DeletionRequest {
  id: number;
  reference: string;
  status: "pending" | "approved" | "rejected" | "completed";
  reason: string;
  user_id: number | null;
  username: string | null;
  email: string | null;
  requested_at: string;
  decided_at: string | null;
  decided_by: number | null;
  decision_note: string;
  completed_at: string | null;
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
      <SuperAdminDashboard />
    </AuthContext.Provider>,
  );
}

describe("super administrator dashboard", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("decides and executes account deletion requests", async () => {
    let deletions: DeletionRequest[] = [
      {
        id: 1,
        reference: "DEL-FICTIF-01",
        status: "pending",
        reason: "fictitious reason",
        user_id: 11,
        username: "fictitious-patient",
        email: "fictitious@example.test",
        requested_at: "2026-12-20T10:00:00Z",
        decided_at: null,
        decided_by: null,
        decision_note: "",
        completed_at: null,
      },
      {
        id: 2,
        reference: "DEL-FICTIF-02",
        status: "approved",
        reason: "",
        user_id: 12,
        username: "fictitious-other",
        email: null,
        requested_at: "2026-12-19T10:00:00Z",
        decided_at: "2026-12-19T12:00:00Z",
        decided_by: 1,
        decision_note: "fictitious approval",
        completed_at: null,
      },
    ];
    const fetchMock = mockRoutes({
      "/api/hospitals/": () => jsonResponse(200, []),
      "/api/super/deletion-requests/": () => jsonResponse(200, { requests: deletions }),
      "/api/super/deletion-requests/1/decision/": (init) => {
        const body = readBody(init);
        deletions = deletions.map((item) =>
          item.id === 1
            ? { ...item, status: body.approve ? "approved" : "rejected" }
            : item,
        );
        return jsonResponse(200, { request: deletions[0] });
      },
      "/api/super/deletion-requests/2/execute/": () => {
        deletions = deletions.map((item) =>
          item.id === 2 ? { ...item, status: "completed" } : item,
        );
        return jsonResponse(200, { request: deletions[1] });
      },
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    renderDashboard();
    await screen.findByText(i18n.t("sadmin.hospitals.empty"));

    fireEvent.click(
      screen.getByRole("tab", { name: i18n.t("sadmin.deletions.title") }),
    );
    expect(await screen.findByText("DEL-FICTIF-01")).toBeInTheDocument();
    expect(screen.getByText(/fictitious reason/)).toBeInTheDocument();
    expect(screen.getByText(/fictitious-patient \(fictitious@example.test\)/)).toBeInTheDocument();
    expect(
      screen.getByText(i18n.t("patient.deletion.status.pending")),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("sadmin.deletions.execute") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("sadmin.deletions.executed"),
    );
    await waitFor(() =>
      expect(
        screen.getByText(i18n.t("patient.deletion.status.completed")),
      ).toBeInTheDocument(),
    );
    expect(
      fetchMock.mock.calls.some(
        ([input]) => String(input) === "/api/super/deletion-requests/2/execute/",
      ),
    ).toBe(true);

    fireEvent.change(
      screen.getByLabelText(i18n.t("sadmin.deletions.note")),
      { target: { value: "fictitious approval note" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("sadmin.deletions.approve") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("sadmin.deletions.decided"),
    );
    const decision = fetchMock.mock.calls.find(
      ([input]) => String(input) === "/api/super/deletion-requests/1/decision/",
    );
    expect(decision).toBeDefined();
    expect(readBody(decision?.[1] as RequestInit)).toEqual({
      approve: true,
      note: "fictitious approval note",
    });
  });

  it("does not execute a deletion when confirmation is cancelled", async () => {
    const fetchMock = mockRoutes({
      "/api/hospitals/": () => jsonResponse(200, []),
      "/api/super/deletion-requests/": () =>
        jsonResponse(200, {
          requests: [
            {
              id: 2,
              reference: "DEL-FICTIF-02",
              status: "approved",
              reason: "",
              user_id: 12,
              username: "fictitious-other",
              email: null,
              requested_at: "2026-12-19T10:00:00Z",
              decided_at: "2026-12-19T12:00:00Z",
              decided_by: 1,
              decision_note: "",
              completed_at: null,
            },
          ],
        }),
    });
    vi.spyOn(window, "confirm").mockReturnValue(false);

    renderDashboard();
    await screen.findByText(i18n.t("sadmin.hospitals.empty"));
    fireEvent.click(
      screen.getByRole("tab", { name: i18n.t("sadmin.deletions.title") }),
    );
    await screen.findByText("DEL-FICTIF-02");
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("sadmin.deletions.execute") }),
    );

    const posts = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(posts).toHaveLength(0);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
