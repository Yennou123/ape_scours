"""Helpers to resolve the language used by backend notices and API responses."""

from __future__ import annotations

from django.utils import translation

#: Languages with a compiled message catalog in backend/locale.
SUPPORTED_LANGUAGES = frozenset({"fr", "ar"})

#: Fallback when an account carries no known language.
DEFAULT_LANGUAGE = "fr"


def language_for(user) -> str:
    """Return the notification language of an account, defaulting to French."""
    language = getattr(user, "language", None)
    if language in SUPPORTED_LANGUAGES:
        return language
    return DEFAULT_LANGUAGE


def _header_quality(parameters: str) -> float:
    """Return the q-value of one Accept-Language entry, defaulting to 1."""
    for parameter in parameters.split(";"):
        name, separator, value = parameter.partition("=")
        if separator and name.strip().lower() == "q":
            try:
                return float(value.strip())
            except ValueError:
                return 0.0
    return 1.0


def language_from_header(header: str | None) -> str:
    """Pick a supported language from an Accept-Language header."""
    if not header:
        return DEFAULT_LANGUAGE

    candidates: list[tuple[float, str]] = []
    for entry in header.split(","):
        tag, separator, parameters = entry.strip().partition(";")
        base = tag.strip().lower().split("-", 1)[0]
        if not base or base == "*":
            continue
        quality = _header_quality(parameters) if separator else 1.0
        if quality > 0:
            candidates.append((quality, base))

    for _quality, language in sorted(candidates, key=lambda item: item[0], reverse=True):
        if language in SUPPORTED_LANGUAGES:
            return language
    return DEFAULT_LANGUAGE


def activate_language(user):
    """Return a translation override context for the account language."""
    return translation.override(language_for(user))
