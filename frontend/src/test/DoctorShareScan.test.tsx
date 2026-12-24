import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import { AuthContext, type AuthValue } from "../auth/context";
import i18n from "../i18n";
import DoctorDashboard from "../pages/doctor/DoctorDashboard";
import { jsonResponse, mockRoutes, setupBrowserMocks } from "./helpers";

const ME = {
  username: "fictitious-qr-doctor",
  role: "doctor" as const,
  totp_confirmed: true,
};

const originalReadyState = Object.getOwnPropertyDescriptor(
  HTMLVideoElement.prototype,
  "readyState",
);
const originalPlay = HTMLVideoElement.prototype.play;
const originalMediaDevices = Object.getOwnPropertyDescriptor(
  navigator,
  "mediaDevices",
);
const originalBarcodeDetector = Object.getOwnPropertyDescriptor(
  window,
  "BarcodeDetector",
);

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

describe("doctor share QR scan", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
    Object.defineProperty(HTMLVideoElement.prototype, "readyState", {
      configurable: true,
      get: () => 4,
    });
    HTMLVideoElement.prototype.play = vi.fn(async () => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    if (originalReadyState) {
      Object.defineProperty(
        HTMLVideoElement.prototype,
        "readyState",
        originalReadyState,
      );
    }
    HTMLVideoElement.prototype.play = originalPlay;
    if (originalMediaDevices) {
      Object.defineProperty(navigator, "mediaDevices", originalMediaDevices);
    } else {
      delete (navigator as unknown as { mediaDevices?: unknown }).mediaDevices;
    }
    if (originalBarcodeDetector) {
      Object.defineProperty(window, "BarcodeDetector", originalBarcodeDetector);
    } else {
      delete (window as unknown as { BarcodeDetector?: unknown })
        .BarcodeDetector;
    }
  });

  it("scans a share QR code, prefills the code and redeems it", async () => {
    const stop = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn(async () => ({
          getTracks: () => [{ stop }],
        })),
      },
    });
    Object.defineProperty(window, "BarcodeDetector", {
      configurable: true,
      value: class {
        detect = vi.fn(async () => [{ rawValue: "ABCD-EFGH-IJKL" }]);
      },
    });
    const fetchMock = mockRoutes({
      "/api/doctor/shares/redeem/": () =>
        jsonResponse(200, {
          patient: 9,
          scope: "read",
          expires_at: "2026-12-20T12:00:00Z",
          allows_write: false,
        }),
    });

    renderDashboard();
    await screen.findByRole("heading", {
      name: i18n.t("dashboard.welcome", { username: ME.username }),
    });

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.scan") }),
    );

    await waitFor(() =>
      expect(
        screen.getByLabelText(i18n.t("doctor.share.code")),
      ).toHaveValue("ABCD-EFGH-IJKL"),
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      i18n.t("doctor.share.scanDetected"),
    );
    expect(stop).toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("doctor.share.redeem") }),
    );
    expect(await screen.findByText(i18n.t("doctor.share.readOnlyNote"))).toBeInTheDocument();
    const redeem = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/api/doctor/shares/redeem/"),
    );
    expect(JSON.parse(String((redeem?.[1] as RequestInit).body))).toEqual({
      code: "ABCD-EFGH-IJKL",
    });
  });
});
