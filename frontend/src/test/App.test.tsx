import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import i18n from "../i18n";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Handler = (init?: RequestInit) => Response;

function mockRoutes(routes: Record<string, Handler>): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const handler = routes[path];
      if (!handler) {
        return jsonResponse(404, { detail: "Not found." });
      }
      return handler(init);
    }),
  );
}

describe("application shell", () => {
  beforeEach(async () => {
    window.history.pushState({}, "", "/");
    await i18n.changeLanguage("fr");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("redirects an anonymous visitor to the login page", async () => {
    mockRoutes({
      "/api/auth/me/": () => jsonResponse(403, { detail: "Not authenticated." }),
    });

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Connexion" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Prototype/)).toBeInTheDocument();
  });

  it("shows the patient dashboard with translated tabs", async () => {
    mockRoutes({
      "/api/auth/me/": () =>
        jsonResponse(200, {
          username: "fictitious-patient",
          role: "patient",
          totp_confirmed: true,
        }),
      "/api/patient/entries/": () => jsonResponse(200, []),
    });

    render(<App />);

    expect(
      await screen.findByRole("heading", {
        name: "Bonjour, fictitious-patient",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Entrées médicales" })).toBeInTheDocument();
    expect(screen.getByText("Aucune entrée pour le moment.")).toBeInTheDocument();
  });

  it("does not show the patient dashboard to a doctor", async () => {
    window.history.pushState({}, "", "/patient");
    mockRoutes({
      "/api/auth/me/": () =>
        jsonResponse(200, {
          username: "fictitious-doctor",
          role: "doctor",
          totp_confirmed: true,
        }),
      "/api/doctor/access-history/": () =>
        jsonResponse(200, { next: null, previous: null, results: [] }),
    });

    render(<App />);

    expect(
      await screen.findByRole("heading", {
        name: "Bonjour, fictitious-doctor",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Entrées médicales" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Accès d'urgence (bris de glace)" })).toBeInTheDocument();
  });
});
