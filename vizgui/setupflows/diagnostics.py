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


def report(connected, server_report=None):
    """The redacted report. ``server_report()`` (connected) returns the
    server's report text, or raises why it can't."""
    from .. import diagnostics
    text = diagnostics.collect("connected desktop" if connected else "standalone")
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
