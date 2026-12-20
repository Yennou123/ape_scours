import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearCsrfToken } from "../api/client";
import i18n from "../i18n";
import PhoneNotificationsTab from "../pages/patient/PhoneNotificationsTab";
import {
  jsonResponse,
  mockRoutes,
  readBody,
  setupBrowserMocks,
} from "./helpers";

const EMPTY_STATUS = {
  phone_configured: false,
  phone_masked: "",
  phone_verified: false,
  sms_notifications_enabled: false,
};

const VERIFIED_STATUS = {
  phone_configured: true,
  phone_masked: "+212•••••••78",
  phone_verified: true,
  sms_notifications_enabled: false,
};

const ENABLED_STATUS = { ...VERIFIED_STATUS, sms_notifications_enabled: true };

describe("patient SMS notifications tab", () => {
  beforeEach(async () => {
    clearCsrfToken();
    setupBrowserMocks();
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("verifies a phone number then enables and disables SMS", async () => {
    const fetchMock = mockRoutes({
      "/api/patient/phone/": () => jsonResponse(200, EMPTY_STATUS),
      "/api/patient/phone/request-code/": (init) => {
        expect(readBody(init)).toEqual({ phone: "0612345678" });
        return jsonResponse(202, { sent: true });
      },
      "/api/patient/phone/verify/": (init) => {
        expect(readBody(init)).toEqual({ code: "123456" });
        return jsonResponse(200, { verified: true, ...VERIFIED_STATUS });
      },
      "/api/patient/phone/notifications/": (init) =>
        jsonResponse(
          200,
          readBody(init).enabled ? ENABLED_STATUS : VERIFIED_STATUS,
        ),
    });

    render(<PhoneNotificationsTab />);

    await screen.findByText(i18n.t("patient.phone.noPhone"));
    expect(
      screen.getByRole("button", { name: i18n.t("patient.phone.enable") }),
    ).toBeDisabled();

    fireEvent.change(
      screen.getByLabelText(i18n.t("patient.phone.phoneLabel")),
      { target: { value: "0612345678" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.request") }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.phone.codeSent"),
    );

    fireEvent.change(
      screen.getByLabelText(i18n.t("patient.phone.codeLabel")),
      { target: { value: "123456" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.verify") }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.phone.verifiedMessage"),
    );
    expect(
      screen.getByText(i18n.t("patient.phone.verified")),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        i18n.t("patient.phone.masked", { phone: VERIFIED_STATUS.phone_masked }),
      ),
    ).toBeInTheDocument();

    const enable = screen.getByRole("button", {
      name: i18n.t("patient.phone.enable"),
    });
    expect(enable).toBeEnabled();
    fireEvent.click(enable);

    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.phone.enabledMessage"),
    );
    expect(screen.getByText(i18n.t("patient.phone.smsOn"))).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.disable") }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      i18n.t("patient.phone.disabledMessage"),
    );
    expect(
      screen.getByText(i18n.t("patient.phone.smsOff")),
    ).toBeInTheDocument();

    expect(document.body.textContent).not.toContain("0612345678");
    const notificationBodies = fetchMock.mock.calls
      .filter(([path]) =>
        String(path).includes("/api/patient/phone/notifications/"),
      )
      .map(([, init]) => readBody(init as RequestInit));
    expect(notificationBodies).toEqual([{ enabled: true }, { enabled: false }]);
  });

  it("shows localized errors for unavailable SMS, bad number and bad code", async () => {
    let requestStatus = 503;
    mockRoutes({
      "/api/patient/phone/": () => jsonResponse(200, EMPTY_STATUS),
      "/api/patient/phone/request-code/": () => {
        if (requestStatus === 503) {
          return jsonResponse(503, {
            detail: "SMS delivery is currently unavailable.",
          });
        }
        if (requestStatus === 400) {
          return jsonResponse(400, { detail: "The phone number is invalid." });
        }
        return jsonResponse(202, { sent: true });
      },
      "/api/patient/phone/verify/": () =>
        jsonResponse(400, { detail: "The code is invalid or expired." }),
    });

    render(<PhoneNotificationsTab />);
    await screen.findByText(i18n.t("patient.phone.noPhone"));

    fireEvent.change(
      screen.getByLabelText(i18n.t("patient.phone.phoneLabel")),
      { target: { value: "0612345678" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.request") }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      i18n.t("patient.phone.unavailable"),
    );

    requestStatus = 400;
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.request") }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      i18n.t("patient.phone.invalidPhone"),
    );

    requestStatus = 202;
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.request") }),
    );
    const codeInput = await screen.findByLabelText(
      i18n.t("patient.phone.codeLabel"),
    );
    fireEvent.change(codeInput, { target: { value: "123456" } });
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("patient.phone.verify") }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      i18n.t("patient.phone.invalidCode"),
    );
  });
});
