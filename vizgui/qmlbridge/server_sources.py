"""A connected VizGui server's media folders and shares, managed natively
(the classic window's ServerSourcesDialog, rebuilt): list, add a folder on
the server, add or edit a share, remove. Same interface as SetupModel's
folders, so FolderList.qml shows either.

Every change goes to the server with the revision it was listed at, so two
windows can't overwrite each other's edit; the server refuses a stale one
and the list is reloaded. Credentials never come back from the server: an
edited share keeps them unless new ones are typed.
"""
from PySide6.QtCore import Property, QObject, Signal, Slot

from ..qtasync import run_async
from ..setupflows import shares
from ..server_client import AdminPairingRequired
from ..setupflows.flow import Done, Field, Form
from .setup import source_row


def folder_flow(existing=None):
    """Name and path of a folder on the server (typed: it's not this computer's)."""
    values = {"name": (existing or {}).get("name", ""), "path": (existing or {}).get("path", "")}
    error = ""
    while True:
        values = dict(values, **(yield Form(
            "Edit server folder" if existing else "Add a folder on the server",
            fields=(Field("path", "Folder on the server", default=values["path"],
                          placeholder="/srv/media/TV", hint="The full path, as the server computer sees it."),
                    Field("name", "Name", default=values["name"], optional=True,
                          placeholder="the folder's name")),
            action="Save", error=error)))
        path = str(values["path"]).strip()
        if not path.startswith("/") and not (len(path) > 2 and path[1] == ":"):
            error = "Type the full path, starting with / (or a drive letter on Windows)."
            continue
        return Done("Saved.", {"source": {"kind": "local", "name": str(values["name"]).strip(), "path": path}})


class ServerSourcesModel(QObject):
    changed = Signal()
    saved = Signal(str)                   # what changed (library and Files reload; the status card says it)

    def __init__(self, backend, flows=None, parent=None, run=run_async):
        super().__init__(parent)
        self._backend = backend
        self._flows = flows
        self._run = run
        self._entries = []
        self._revision = None
        self._server = None
        self._busy = False
        self._status = ""
        backend.statusChanged.connect(self._server_status)

    sources = Property("QVariantList", lambda self: [
        dict(source_row({"name": e.get("name", ""), "kind": e.get("kind"),
                         "smb": {"server": e.get("server", ""), "share": e.get("share", "")}
                         if e.get("kind") == "smb" else None, "path": e.get("path", "")}),
             editable=True) for e in self._entries], notify=changed)
    busy = Property(bool, lambda self: self._busy, notify=changed)
    loaded = Property(bool, lambda self: self._revision is not None, notify=changed)
    status = Property(str, lambda self: self._status, notify=changed)

    def _say(self, text):
        self._status = text
        self.changed.emit()

    def _server_status(self, status):
        """Someone else changed the server's sources: list them again."""
        if self._busy or self._server is None or not isinstance(status, dict):
            return
        identity = status.get("server") or {}
        if (identity.get("instance_id") != self._server.get("instance_id")
                or status.get("sources_revision") != self._revision):
            self.load()

    def _call(self, action, done, **payload):
        controller = getattr(self._backend, "controller", None)
        if controller is None or not self._backend.connected:
            self._say("Connect to the server to change its folders")
            return
        server = dict(self._server) if self._server else (controller.snapshot or {}).get("server") or {}
        self._busy = True
        self.changed.emit()

        def work():
            try:
                return controller.client.manage_sources(server, action, **payload)
            except AdminPairingRequired:
                return {"error": "To see or change this server's folders, enter its admin code"}
            except Exception:                         # noqa: BLE001 - the outcome is unknown
                return ({"error": "Couldn't reach the server"} if action == "list" else
                        {"outcome": "uncertain", "error": "The connection dropped; check the list before trying again"})

        def finished(result):
            self._busy = False
            done(result if isinstance(result, dict) else {"error": "No answer from the server"})
        self._run(work, finished)

    @Slot()
    def load(self, message=""):
        if self._busy:
            return

        def received(result):
            entries, revision, identity = result.get("sources"), result.get("revision"), result.get("server")
            if result.get("ok") is not True or not isinstance(entries, list) \
                    or type(revision) is not int or not isinstance(identity, dict):
                self._revision = None
                self._say(str(result.get("error") or "The server sent something unexpected"))
                return
            self._entries, self._revision, self._server = entries, revision, identity
            self._say(message)
        self._call("list", received)

    def _submit(self, action, done_text, **payload):
        def completed(result):
            if result.get("ok") is True:
                self._backend.refresh()
                self.load(done_text)
                self.saved.emit(done_text)
            else:
                prefix = ("Couldn't confirm the change" if result.get("outcome") == "uncertain"
                          else "The server didn't change it")
                self.load(f"{prefix}: {result.get('error', 'no reason given')}")
        self._call(action, completed, revision=self._revision, **payload)

    # ── the same actions as SetupModel's folders ──────────────────────────

    @Slot()
    def chooseFolder(self):
        if self._flows is not None and self.loaded:
            self._flows.start("Add a folder on the server", folder_flow(),
                              lambda r: self._submit("add", "Added the folder", source=r["source"]))

    @Slot()
    def addShare(self):
        # The server connects to the share, not this computer: no test here,
        # and not "this computer's saved login".
        if self._flows is not None and self.loaded:
            self._flows.start("Add a network share to the server", shares.share_flow(allow_system=False),
                              lambda r: self._submit("add", f"Added {r['source']['name']}", source=r["source"]))

    @Slot(int)
    def editShare(self, index):
        if self._flows is None or not self.loaded or not 0 <= index < len(self._entries):
            return
        entry = self._entries[index]
        if entry.get("kind") == "smb":
            flow = shares.share_flow(entry, allow_system=False)

            def edited(r):
                self._submit("edit", f"Saved {r['source']['name']}", index=index, source=r["source"],
                             keep_credentials=r["keep_credentials"])
        else:
            flow = folder_flow(entry)

            def edited(r):
                self._submit("edit", "Saved the folder", index=index, source=r["source"])
        self._flows.start(f"Edit {entry.get('name') or 'the source'}", flow, edited)

    @Slot(int)
    def removeFolder(self, index):
        if self.loaded and 0 <= index < len(self._entries):
            name = self._entries[index].get("name") or "the source"
            self._submit("remove", f"Removed {name}. Its files weren't touched.", index=index)
