"""Helpers to resolve the language used for backend notifications."""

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


def activate_language(user):
    """Return a translation override context for the account language."""
    return translation.override(language_for(user))
