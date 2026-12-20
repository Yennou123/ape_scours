import { vi } from "vitest";

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function fileResponse(
  content: string,
  headers: Record<string, string> = {},
): Response {
  return new Response(new Blob([content]), { status: 200, headers });
}

export type Handler = (
  init?: RequestInit,
  path?: string,
) => Response | Promise<Response>;

export function mockRoutes(routes: Record<string, Handler>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const handler = routes[path] ?? routes[path.split("?")[0]];
    if (!handler) {
      return jsonResponse(404, { detail: "Not found." });
    }
    return handler(init, path);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function readBody(init?: RequestInit): Record<string, unknown> {
  return JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
}

export function setupBrowserMocks(): void {
  document.cookie = "csrftoken=fictitious-csrf-token; path=/";
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(() => "blob:fictitious"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
}
