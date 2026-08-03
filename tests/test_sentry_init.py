"""
tests/test_sentry_init.py
============================
Sentry SDK was installed and configured (settings.SENTRY_DSN) but
sentry_sdk.init() was never called anywhere in the app (audit #14) — no
error was ever actually reported despite the app believing it had
tracking. app/core/sentry.py:init_sentry() (called from main.py) fixes
that; this tests init_sentry() in isolation rather than reloading the
entire main module (which also registers every router and all
middleware — reloading it mid test-session risks duplicate registration
against the app instance every other test already imported).

No live Sentry DSN is configured in this dev environment (.env has none),
so this can't be verified end-to-end against a real Sentry project — this
test uses a syntactically valid but fake DSN (Sentry's SDK validates DSN
format and constructs a real client without making any network call until
an event is actually captured).

Placeholder/crash-proofing regression coverage
--------------------------------------------------
.env previously shipped with SENTRY_DSN=<REPLACE_ME> -- neither empty nor
a real DSN, which the old `if not settings.SENTRY_DSN` check let straight
through to sentry_sdk.init(), which raised BadDsn and crashed the entire
app at cold start. Sentry is optional monitoring; it must never be able
to take startup down with it -- see the placeholder-pattern and
malformed-DSN tests below.

Test isolation
-----------------
Every test here mutates the process-global sentry_sdk.Hub.current client
binding -- there's no way to test init_sentry() (which itself binds a
real, global client when successful) without doing so. Left unmanaged,
this leaked into unrelated tests in OTHER files: the moment
test_init_sentry_initializes_client_when_dsn_set below calls the real
sentry_sdk.init() (needed to verify actual SDK wiring, not a mock),
sentry_sdk's StarletteIntegration.setup_once() permanently monkey-patches
Starlette's exception-handling middleware __init__ for the rest of the
process -- sentry_sdk has no supported "uninstall integration" API, so
this can never be undone, only worked around. That patched exception
handler calls sentry_sdk.get_client().get_integration(StarletteIntegration)
on every real HTTP request that raises; once Hub.current.client has since
been unbound (None) -- including by this file's OWN other tests, which
legitimately need to verify init_sentry() leaves no client bound for a
missing/placeholder DSN -- that raises AttributeError deep inside
Sentry's own middleware, crashing an otherwise-unrelated test in a
completely different file the instant it makes a real HTTP request that
raises, purely because of pytest's collection order that day.

Fix (_isolate_sentry_hub fixture below): snapshot Hub.current.client
before every test in this file and restore that exact snapshot after --
a true per-test save/restore, so one test's manipulation is invisible to
whichever test runs next, regardless of order. The one deliberate
exception: once ANY test here has caused a real client to be bound (i.e.
the Starlette patch has become permanently installed for this process),
restoring a later test's pre-test None is no longer safe -- "no client
bound" stops being a safe state to reproduce the moment that patch
exists. In that situation the fixture rebinds a fresh, harmless real
client (same fake DSN, same integrations) instead of None, so every test
that runs afterward -- in this file or any other -- always finds
Hub.current.client either genuinely unset (patch never installed yet) or
a real client with the integration attached (patch installed and
accounted for), never the broken in-between.
"""

import pytest
import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from app.core.sentry import _looks_configured, init_sentry

_FAKE_DSN = "https://fakekey@o0.ingest.sentry.io/0"

# Process-wide (module-level, not per-test): once True, some test in this
# file has caused sentry_sdk's Starlette exception-handler patch to be
# installed -- see the module docstring's "Test isolation" section for
# why that makes a bare `None` client unsafe for every test afterward.
_real_client_ever_installed = False


def _make_harmless_real_client() -> sentry_sdk.Client:
    """A real Client with the same integrations init_sentry() itself
    would attach (so get_integration(StarletteIntegration) resolves, the
    actual thing the crash needs) but dsn=None rather than a DSN string --
    sentry_sdk.transport.make_transport only constructs a real transport
    when options["dsn"] is truthy (see that function's own source), so
    this client's self.transport stays None: nothing it ever captures can
    attempt a network send, unlike binding a client with a fake-but-
    syntactically-valid DSN (confirmed empirically: that variant logged
    "Sentry is attempting to send pending events" and stalled process
    teardown by ~2s once a later test's real exception got captured)."""
    return sentry_sdk.Client(
        dsn=None,
        integrations=[StarletteIntegration(), FastApiIntegration()],
        auto_enabling_integrations=False,
        send_default_pii=False,
    )


@pytest.fixture(autouse=True)
def _isolate_sentry_hub():
    """Applies to every test in this file automatically -- see the module
    docstring's "Test isolation" section for the full mechanism and why
    this can't be a plain snapshot/restore."""
    global _real_client_ever_installed
    original_client = sentry_sdk.Hub.current.client

    yield

    if sentry_sdk.Hub.current.client is not None:
        _real_client_ever_installed = True

    if original_client is None and _real_client_ever_installed:
        sentry_sdk.Hub.current.bind_client(_make_harmless_real_client())
    else:
        sentry_sdk.Hub.current.bind_client(original_client)


def test_init_sentry_returns_false_and_noops_without_dsn(monkeypatch):
    monkeypatch.setattr("app.core.sentry.settings.SENTRY_DSN", "")
    sentry_sdk.Hub.current.bind_client(None)

    result = init_sentry()

    assert result is False
    assert sentry_sdk.Hub.current.client is None


def test_init_sentry_initializes_client_when_dsn_set(monkeypatch):
    monkeypatch.setattr("app.core.sentry.settings.SENTRY_DSN", "https://fakekey@o0.ingest.sentry.io/0")
    sentry_sdk.Hub.current.bind_client(None)

    result = init_sentry()

    assert result is True
    client = sentry_sdk.Hub.current.client
    assert client is not None
    assert client.dsn == "https://fakekey@o0.ingest.sentry.io/0"
    # No manual cleanup here -- _isolate_sentry_hub's teardown handles it
    # (and specifically does NOT revert to the pre-test None; see its
    # docstring for why that would be unsafe once this test has run).


def test_init_sentry_noops_and_does_not_raise_for_unfilled_placeholder(monkeypatch):
    """The exact real-world bug: .env shipped with the literal
    ".env.example" placeholder value, never actually replaced. Must no-op
    cleanly, not crash app startup with BadDsn."""
    monkeypatch.setattr("app.core.sentry.settings.SENTRY_DSN", "<REPLACE_ME>")
    sentry_sdk.Hub.current.bind_client(None)

    result = init_sentry()

    assert result is False
    assert sentry_sdk.Hub.current.client is None


def test_init_sentry_noops_for_other_common_placeholder_spellings(monkeypatch):
    for placeholder in ["REPLACE_ME", "CHANGE_ME", "your-dsn-here", "YOUR_DSN", "TODO", "  <SENTRY_DSN>  "]:
        monkeypatch.setattr("app.core.sentry.settings.SENTRY_DSN", placeholder)
        sentry_sdk.Hub.current.bind_client(None)

        assert init_sentry() is False, f"expected {placeholder!r} to be treated as unconfigured"
        assert sentry_sdk.Hub.current.client is None


def test_init_sentry_does_not_raise_for_a_malformed_non_placeholder_dsn(monkeypatch):
    """A second, independent backstop: even a DSN that doesn't match the
    placeholder pattern but is invalid some other way must not crash
    startup -- init_sentry() catches it, logs, and returns False."""
    monkeypatch.setattr("app.core.sentry.settings.SENTRY_DSN", "not-a-real-dsn-at-all")
    sentry_sdk.Hub.current.bind_client(None)

    result = init_sentry()

    assert result is False
    assert sentry_sdk.Hub.current.client is None


def test_looks_configured_accepts_real_dsn_and_rejects_placeholders_and_blank():
    assert _looks_configured("https://fakekey@o0.ingest.sentry.io/0") is True
    assert _looks_configured("") is False
    assert _looks_configured("   ") is False
    assert _looks_configured("<REPLACE_ME>") is False
    assert _looks_configured("replace_me") is False
    assert _looks_configured("your-dsn-here") is False
