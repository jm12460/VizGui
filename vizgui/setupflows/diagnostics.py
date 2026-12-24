"""Diagnostics shared by both interfaces: Test connection's results as rows,
and the redacted report for bug reports (this computer's, plus the server's
when connected). The checks are ``vizgui.setupcheck``; the report is
``vizgui.diagnostics``.
"""
from .. import setupcheck


def test_rows(results):
    """setupcheck results as display rows."""
    return [{"status": status, "name": str(name), "detail": str(detail)}
            for status, name, detail in results]


def headline(results):
    """'Everything checks out.' / '2 problems found.' / nothing to test."""
    return setupcheck.summary(results).splitlines()[0]


def server_note():
    """Connected: what this computer's test can't see."""
    return (setupcheck.WARN, "The server's folders and shares",
            "Not checked from here: they're on the server computer. Browse them in Settings → "
            "Media sources to see that they open.")


def tvs_note(server):
    """Standalone beside a server: the TVs answer, but aren't this app's."""
    return (setupcheck.WARN, "Casting from this app",
            f"Off: {server} controls the TVs. Connect to the server to cast; VLC on this PC "
            "works either way.")


def report(connected, server_report=None, tvs_at=""):
    """The redacted report. ``server_report()`` (connected) returns the
    server's report text, or raises why it can't. ``tvs_at``: standalone
    beside a server, which has the TVs and the phone remote."""
    from .. import diagnostics
    mode = ("connected desktop" if connected
            else f"standalone, TVs controlled by {tvs_at}" if tvs_at else "standalone")
    text = diagnostics.collect(mode, phone_by="the server" if connected else tvs_at)
    if connected and server_report is not None:
        try:
            text += "\n\n# Server\n\n" + server_report()
        except Exception as exc:              # noqa: BLE001 - said in the report
            text += f"\n\n# Server\n\nServer report unavailable: {exc}"
    return text


def server_report_from(client, server):
    """The ``server_report`` callable for ``report``, via the admin API."""
    def fetch():
        result = client.manage_sources(server or {}, "diagnostics")
        if result.get("ok") is True and isinstance(result.get("report"), str):
            return result["report"]
        raise RuntimeError(result.get("error", "unknown error"))
    return fetch
