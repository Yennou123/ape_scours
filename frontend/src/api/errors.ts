import type { TFunction } from "i18next";

import { ApiError } from "./client";

export function errorMessage(error: unknown, t: TFunction): string {
  if (error instanceof ApiError) {
    const detail = error.detail();
    if (detail) {
      return detail;
    }
    if (error.status === 429) {
      return t("errors.rateLimited");
    }
    if (error.status === 503) {
      return t("errors.unavailable");
    }
    if (error.status === 401) {
      return t("errors.unauthorized");
    }
    if (error.status === 403) {
      return t("errors.forbidden");
    }
    if (error.status === 404) {
      return t("errors.notFound");
    }
    if (error.status === 400) {
      const fields = error.fieldErrors();
      return fields.length > 0 ? fields.join(" ") : t("errors.validation");
    }
    return t("errors.generic");
  }
  if (error instanceof TypeError) {
    return t("errors.network");
  }
  return t("errors.generic");
}
