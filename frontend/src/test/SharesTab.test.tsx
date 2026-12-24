import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import SharesTab from "../pages/patient/SharesTab";
import { jsonResponse, mockRoutes, readBody, setupBrowserMocks } from "./helpers";

vi.mock("qrcode", () => ({
  default: {
    toDataURL: vi.fn(async (value: string) => `data:image/png;base64,${value}`),
  },
}));

interface ShareGrant {
  id: number;
  scope: string;
  created_at: string;
  expires_at: string;
  redeemed_at: string | null;
  revoked_at: string | null;
  is_usable: boolean;
  allows_write: boolean;
}

describe("patient shares tab", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("shows a QR code for the share code once, then refreshes it", async () => {
    let shares: ShareGrant[] = [];
    const codes = ["ABCD-EFGH-IJKL", "WXYZ-1234-5678"];
    let created = 0;
    const fetchMock = mockRoutes({
      "/api/patient/shares/": (init) => {
        if (init?.method === "POST") {
          const code = codes[created];
          const grant: ShareGrant = {
            id: created + 1,
            scope: String(readBody(init).scope),
            created_at: "2026-12-20T10:00:00Z",
            expires_at: "2026-12-20T10:15:00Z",
            redeemed_at: null,
            revoked_at: null,
            is_usable: true,
            allows_write: false,
          };
          created += 1;
          shares = [grant, ...shares];
          return jsonResponse(201, { grant, code });
        }
        return jsonResponse(200, shares);
      },
    });

    render(<SharesTab />);
    await screen.findByText(i18n.t("patient.shares.empty"));
    expect(
      screen.queryByAltText(i18n.t("patient.shares.qrLabel")),
    ).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.shares.create") }),
    );

    expect(await screen.findByText(codes[0])).toBeInTheDocument();
    const firstQr = await screen.findByAltText(i18n.t("patient.shares.qrLabel"));
    expect(firstQr).toHaveAttribute("src", `data:image/png;base64,${codes[0]}`);

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.shares.create") }),
    );

    expect(await screen.findByText(codes[1])).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByAltText(i18n.t("patient.shares.qrLabel")),
      ).toHaveAttribute("src", `data:image/png;base64,${codes[1]}`),
    );
    expect(screen.queryByText(codes[0])).not.toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === "POST",
    );
    expect(posts).toHaveLength(2);
  });
});
