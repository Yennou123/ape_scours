import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  api,
  ApiError,
  clearCsrfToken,
  parseDownloadFilename,
} from "../api/client";
import i18n from "../i18n";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  beforeEach(async () => {
    clearCsrfToken();
    document.cookie = "csrftoken=fictitious-csrf-token; path=/";
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("performs a plain GET without a CSRF header", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await api<{ ok: boolean }>("/api/auth/me/");

    expect(result).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe("/api/auth/me/");
    expect((init.headers as Record<string, string>)["X-CSRFToken"]).toBeUndefined();
    expect(init.credentials).toBe("same-origin");
  });

  it("sends the active interface language in Accept-Language", async () => {
    await i18n.changeLanguage("ar");
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);

    await api("/api/auth/me/");

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>)["Accept-Language"]).toBe("ar");
  });

  it("fetches a CSRF token before an unsafe request and sends it", async () => {
    clearCsrfToken();
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === "/api/auth/csrf/") {
        return jsonResponse(200, { csrfToken: "fictitious-token" });
      }
      expect((init?.headers as Record<string, string>)["X-CSRFToken"]).toBe(
        "fictitious-token",
      );
      return jsonResponse(201, { created: true });
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = await api<{ created: boolean }>("/api/patient/entries/", {
      method: "POST",
      body: { entry_type: "allergy" },
    });
    await api("/api/patient/entries/", { method: "POST", body: { entry_type: "allergy" } });

    expect(first).toEqual({ created: true });
    const csrfCalls = fetchMock.mock.calls.filter(
      (call) => String(call[0]) === "/api/auth/csrf/",
    );
    expect(csrfCalls).toHaveLength(1);
  });

  it("returns undefined on 204", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(null, { status: 204 })),
    );

    expect(await api("/api/auth/logout/", { method: "POST" })).toBeUndefined();
  });

  it("throws an ApiError carrying the status and payload", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(400, { reason: ["Invalid reason."] })),
    );

    await expect(
      api("/api/patient/account-deletion/", {
        method: "POST",
        body: { reason: "x" },
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 400,
      data: { reason: ["Invalid reason."] },
    });

    try {
      await api("/api/patient/account-deletion/", { method: "POST", body: {} });
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).fieldErrors()).toEqual(["Invalid reason."]);
    }
  });

  it("reads plain and RFC 5987 download filenames", () => {
    expect(
      parseDownloadFilename('attachment; filename="record.pdf"', "fallback.bin"),
    ).toBe("record.pdf");
    expect(
      parseDownloadFilename(
        "attachment; filename*=UTF-8''dossier%20fictif.pdf",
        "fallback.bin",
      ),
    ).toBe("dossier fictif.pdf");
    expect(parseDownloadFilename("", "fallback.bin")).toBe("fallback.bin");
  });

  it("sends multipart uploads without forcing a JSON content type", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const headers = init?.headers as Record<string, string>;
      expect(headers["Content-Type"]).toBeUndefined();
      expect(init?.body).toBeInstanceOf(FormData);
      return jsonResponse(201, { uid: "fictitious" });
    });
    vi.stubGlobal("fetch", fetchMock);

    const form = new FormData();
    form.append("file", new Blob(["%PDF-1.7"]), "record.pdf");
    await api("/api/patient/documents/", { method: "POST", formData: form });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
