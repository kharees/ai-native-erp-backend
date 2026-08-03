"""
app/core/sentry.py
====================
Sentry SDK was installed and configured (settings.SENTRY_DSN existed as a
setting) but sentry_sdk.init() was never called anywhere in the app (audit
#14) — no error was ever actually reported to Sentry despite the app
believing it had error tracking.

Split into its own function (rather than inline in main.py) specifically so
it's unit-testable without reloading the entire main module (which also
registers every router and all middleware — reloading it mid test-session
risks duplicate registration against the app instance every other test
already imported).

Sentry must never be able to crash app startup
-------------------------------------------------
It's optional monitoring, not a required dependency -- a bad or
placeholder DSN should degrade to "error tracking disabled", never take
the whole app down with it. Two independent guards:
  1. _looks_configured() below treats an unfilled placeholder (e.g. the
     literal ".env.example" value "<REPLACE_ME>") the same as
     empty/unset -- a real, previously-hit bug: .env shipping with
     SENTRY_DSN=<REPLACE_ME> (never actually replaced, and not empty
     either) passed the old `if not settings.SENTRY_DSN` check and was
     handed straight to sentry_sdk.init(), which raised BadDsn
     ("Unsupported scheme ''") and crashed the app at cold start before a
     single request could be served.
  2. sentry_sdk.init() itself is still wrapped in try/except as a second,
     independent backstop -- even a DSN that doesn't match the placeholder
     pattern but is malformed some other way (typo, wrong format, a
     future Sentry SDK validating something more strictly) logs an error
     and continues instead of propagating.
"""

import re

import structlog

from app.core.config import settings

log = structlog.get_logger(__name__)

# Matches an unfilled .env.example-style placeholder: angle brackets
# around anything ("<REPLACE_ME>", "<YOUR_SENTRY_DSN>", ...), or one of a
# few common bare tokens people leave behind without brackets. Deliberately
# broad rather than trying to fully validate DSN syntax -- the goal is
# catching "this was never actually configured", not validating a URL;
# sentry_sdk.init()'s own try/except below is the backstop for anything
# that slips past this and still turns out to be invalid.
_PLACEHOLDER_PATTERN = re.compile(
    r"^\s*(<.*>|replace_me|change_me|your[_-]?dsn([_-]?here)?|todo|tbd|xxx+)\s*$",
    re.IGNORECASE,
)


def _looks_configured(dsn: str) -> bool:
    """False for empty/unset, whitespace-only, or an unfilled placeholder
    value -- True only for something that looks like it was actually
    meant to be a real DSN."""
    stripped = dsn.strip()
    if not stripped:
        return False
    return not _PLACEHOLDER_PATTERN.match(stripped)


def init_sentry() -> bool:
    """
    Initializes the Sentry SDK if settings.SENTRY_DSN is configured (see
    _looks_configured above). No-ops (and logs why, at INFO) if it isn't
    -- this dev environment's .env has SENTRY_DSN empty by default, so
    this path is exercised by unit test with a fake DSN (see
    tests/test_sentry_init.py), not verified against a live Sentry
    project.

    Never raises: an unconfigured/placeholder DSN no-ops cleanly, and
    sentry_sdk.init() itself failing for any other reason (malformed DSN,
    etc.) logs an ERROR and returns False rather than propagating --
    monitoring must never be able to take the app down with it.

    Returns True if Sentry was initialized, False otherwise.
    """
    dsn = settings.SENTRY_DSN
    if not _looks_configured(dsn):
        log.info("sentry_not_configured", detail="SENTRY_DSN unset or a placeholder — error tracking disabled")
        return False

    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration

    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=settings.ENVIRONMENT,
            release=settings.APP_VERSION,
            integrations=[StarletteIntegration(), FastApiIntegration()],
            # Sentry's default behavior auto-detects and enables an integration
            # for every installed package it recognizes — including a Langchain
            # integration, since langchain/langchain-openai are declared
            # dependencies here (for the AI provider work). Importing that
            # integration transitively imports `langsmith`, which is broken
            # under the Python version this is installed against (a stdlib
            # ForwardRef._evaluate() signature change breaks langsmith's
            # pydantic v1 compat shim — a real, pre-existing, unrelated
            # dependency incompatibility this surfaced). Only the two
            # integrations explicitly listed above are needed; disabling
            # auto-detection avoids importing anything else.
            auto_enabling_integrations=False,
            # Errors are always captured; traces are sampled to control volume/cost.
            traces_sample_rate=0.1 if settings.ENVIRONMENT == "production" else 1.0,
            send_default_pii=False,
        )
    except Exception as exc:
        # Whatever went wrong (malformed DSN, network config issue at
        # init time, a future SDK version validating something new) --
        # monitoring is optional; the app starting is not.
        log.error("sentry_init_failed", error=str(exc), detail="Error tracking disabled — continuing without it")
        return False

    log.info("sentry_initialized", environment=settings.ENVIRONMENT)
    return True
