import i18n from "../i18n";

function languageHeader(): string {
  return i18n.language === "ar" ? "ar" : "fr";
}

export class ApiError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(status: number, data: unknown) {
    super(`API request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }

  detail(): string | null {
    if (this.data && typeof this.data === "object" && "detail" in this.data) {
      const detail = (this.data as { detail?: unknown }).detail;
      if (typeof detail === "string") {
        return detail;
      }
    }
    return null;
  }

  fieldErrors(): string[] {
    if (!this.data || typeof this.data !== "object") {
      return [];
    }
    const messages: string[] = [];
    for (const [field, value] of Object.entries(this.data)) {
      if (field === "detail") {
        continue;
      }
      if (Array.isArray(value)) {
        for (const item of value) {
          messages.push(typeof item === "string" ? item : JSON.stringify(item));
        }
      } else if (typeof value === "string") {
        messages.push(value);
      }
    }
    return messages;
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

let csrfToken: string | null = null;

function readCsrfCookie(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const match = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("csrftoken="));
  return match ? decodeURIComponent(match.slice("csrftoken=".length)) : null;
}

export function clearCsrfToken(): void {
  csrfToken = null;
}

export async function fetchCsrfToken(): Promise<string> {
  if (csrfToken) {
    return csrfToken;
  }
  const cookie = readCsrfCookie();
  if (cookie) {
    csrfToken = cookie;
    return cookie;
  }
  const response = await fetch("/api/auth/csrf/", {
    credentials: "same-origin",
    headers: { Accept: "application/json", "Accept-Language": languageHeader() },
  });
  if (!response.ok) {
    throw new ApiError(response.status, null);
  }
  const data = (await response.json()) as { csrfToken: string };
  csrfToken = data.csrfToken ?? readCsrfCookie();
  if (!csrfToken) {
    throw new ApiError(500, null);
  }
  return csrfToken;
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  formData?: FormData;
}

async function parseBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    return response.json();
  }
  const text = await response.text();
  return text ? { detail: text } : null;
}

export async function api<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Accept-Language": languageHeader(),
  };

  let body: BodyInit | undefined;
  if (options.formData) {
    body = options.formData;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  if (!SAFE_METHODS.has(method)) {
    headers["X-CSRFToken"] = await fetchCsrfToken();
  }

  const response = await fetch(path, {
    method,
    headers,
    body,
    credentials: "same-origin",
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const data = await parseBody(response);

  if (!response.ok) {
    if (response.status === 403) {
      // The CSRF token may have rotated after a login; fetch a fresh one next time.
      clearCsrfToken();
    }
    throw new ApiError(response.status, data);
  }

  return data as T;
}

export function parseDownloadFilename(
  disposition: string,
  fallbackName: string,
): string {
  const extended = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (extended) {
    try {
      return decodeURIComponent(extended[1].trim());
    } catch {
      return extended[1].trim();
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(disposition);
  return plain ? plain[1] : fallbackName;
}

export async function downloadFile(
  path: string,
  fallbackName: string,
): Promise<void> {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: { "Accept-Language": languageHeader() },
  });
  if (!response.ok) {
    throw new ApiError(response.status, await parseBody(response));
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") ?? "";
  const filename = parseDownloadFilename(disposition, fallbackName);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
