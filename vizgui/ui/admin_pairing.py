"""Ask for a remote server's admin code before managing it."""
from PySide6.QtWidgets import QMessageBox

from ..qtasync import run_async
from ..qtpopups import message, text_input


def ensure_admin(parent, client, then, cancelled=None):
    """Run ``then`` once ``client`` may manage its server: at once for the
    server machine or an already paired computer, otherwise after the admin
    code is entered (and saved for next time)."""
    if getattr(client, "needs_admin", False) is not True:
        then()
        return
    text_input(parent, "Manage this server",
               "This server runs on another computer. Enter its admin code, shown "
               "on the server machine in Setup → Server:",
               lambda code: _pair(parent, client, code, then, cancelled))


def _pair(parent, client, code, then, cancelled):
    def work():
        try:
            return client.secure_pair("admin", code)
        except Exception as exc:
            return {"ok": False, "error": str(exc) or "Could not reach the server"}

    def done(result):
        if isinstance(result, dict) and result.get("ok") is True:
            from ..server_client import remember_remote
            try:
                remember_remote(client)
            except Exception:
                pass            # paired for this session even if saving failed
            then()
            return
        if isinstance(result, dict) and result.get("locked"):
            from ..attempts import wait_text
            text = (f"Too many wrong codes. Try again in {wait_text(result.get('retry_after'))}, "
                    "or make a new admin code on the server machine (Setup → Server).")
        else:
            text = (result or {}).get("error") or "That admin code is not right."
        message(parent, "Manage this server", text, QMessageBox.Warning)
        if cancelled:
            cancelled()
    run_async(work, done)
