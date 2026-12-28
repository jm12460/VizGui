"""The phone remote for QML: its address, PIN and QR code (both modes), and
in standalone mode the phone web server itself, as the classic window runs
it (including handing the port to a VizGui server that starts later)."""
import base64

from PySide6.QtCore import Property, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider

from ..qtasync import run_async
from ..setupflows import phone as phone_setup

HANDOFF_POLL_MS = 3000


def qr_image(data, box=8, border=3):
    """``data`` as a QR QImage (qrcode's module matrix painted with QPainter,
    which is safe off the GUI thread, unlike QPixmap). None without qrcode."""
    try:
        import qrcode
    except Exception:
        return None
    qr = qrcode.QRCode(border=border, box_size=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    size = len(matrix) * box
    img = QImage(size, size, QImage.Format_RGB32)
    img.fill(QColor("white"))
    painter = QPainter(img)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("black"))
    for y, row in enumerate(matrix):
        for x, on in enumerate(row):
            if on:
                painter.drawRect(x * box, y * box, box, box)
    painter.end()
    return img


def qr_url(text):
    return "image://qr/" + base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class QrProvider(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.Image)

    def requestImage(self, token, size, requested):
        padded = token + "=" * (-len(token) % 4)
        try:
            text = base64.urlsafe_b64decode(padded.encode()).decode()
        except Exception:
            text = ""
        image = qr_image(text) if text else None
        if image is None:
            image = QImage(1, 1, QImage.Format_ARGB32)
            image.fill(0)
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        return image


class PhoneModel(QObject):
    """What the phone needs to pair. The PIN changes after each phone pairs,
    so while the pairing view is open it re-reads every 2 seconds."""
    changed = Signal()

    def __init__(self, backend, parent=None, run=run_async):
        super().__init__(parent)
        self._backend = backend
        self._run = run
        self._address = ""
        self._pin = ""
        self._whose = ""                  # whom the code is for ("": anyone), None: not said yet
        self._error = ""
        self._port = 0                    # the phone page's port (server's when connected)
        self._devices = []                # setupflows.phone.device_row dicts
        self._devices_error = ""
        self._firewall = {"command": "", "text": ""}
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh)

    address = Property(str, lambda self: self._address, notify=changed)
    pin = Property(str, lambda self: self._pin, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)
    qr = Property(str, lambda self: qr_url(f"{self._address}/#p={self._pin}")
                  if self._address and self._pin and self._whose is not None else "", notify=changed)
    # With several people the code is only shown once it's said whose the phone is.
    asks = Property(bool, lambda self: self._whose is None, notify=changed)
    whose = Property(str, lambda self: self._whose or "", notify=changed)
    port = Property(int, lambda self: self._port or self._config_port(), notify=changed)
    devices = Property("QVariantList", lambda self: list(self._devices), notify=changed)
    devicesError = Property(str, lambda self: self._devices_error, notify=changed)
    firewallCommand = Property(str, lambda self: self._firewall["command"], notify=changed)
    firewallText = Property(str, lambda self: self._firewall["text"], notify=changed)
    # Port and firewall are this computer's: standalone, or a server on this computer.
    local = Property(bool, lambda self: self._is_local(), notify=changed)

    def _config_port(self):
        from .. import config
        return int(config.CFG.get("web", {}).get("port", phone_setup.DEFAULT_PORT) or 0)

    def _is_local(self):
        if self._backend.mode != "connected":
            return True
        client = getattr(getattr(self._backend, "controller", None), "client", None)
        return str(getattr(client, "host", "") or "") in ("127.0.0.1", "localhost", "::1", "")

    def _set(self, address, pin, error="", whose=""):
        if (address, pin, error, whose) != (self._address, self._pin, self._error, self._whose):
            paired = whose is None and self._whose is not None and self._address == address
            self._address, self._pin, self._error, self._whose = address, pin, error, whose
            self.changed.emit()
            if paired:                    # the code was used: it's in the list now
                self.loadDevices()

    def _show_code(self, result):
        """What the server said about its code (pairing_get and the like)."""
        self._port = int(result.get("port") or 0)
        self._set(f"http://{result.get('host')}:{result.get('port')}", str(result["pin"]),
                  "" if result.get("ok") else str(result.get("error", "")), result.get("whose", ""))

    @Slot()
    def watch(self):
        self.refresh()
        self._timer.start()

    @Slot()
    def stopWatching(self):
        self._timer.stop()

    @Slot()
    def refresh(self):
        if self._backend.mode != "connected":
            from .. import config
            from ..net import local_ip
            web = config.CFG.get("web", {})
            if not web.get("enabled", True):
                self._set("", "", "The phone remote is turned off (Settings → Server and phone)")
                return
            if getattr(self._backend, "phone_error", ""):
                self._set("", "", self._backend.phone_error)
                return
            self._set(f"http://{local_ip()}:{web.get('port', 8950)}", str(web.get("pin", "")),
                      whose=self._backend.engine.pairing_for())
            return
        controller = getattr(self._backend, "controller", None)
        if controller is None:
            return

        def work():
            server = (controller.snapshot or {}).get("server") or {}
            try:
                return controller.client.manage_sources(server, "pairing_get")
            except Exception as exc:                      # noqa: BLE001 - shown to the user
                return {"ok": False, "error": str(exc)}

        def done(result):
            if isinstance(result, dict) and result.get("ok") and result.get("pin"):
                self._show_code(result)
            else:
                self._set("", "", "Couldn't get the phone code from the server: "
                          + str((result or {}).get("error", "no answer")
                                if isinstance(result, dict) else "no answer"))
        self._run(work, done)

    @Slot(str)
    def pairFor(self, who):
        """Whose the next phone or computer is ("": anyone's); then its code shows."""
        if self._backend.mode != "connected":
            try:
                self._backend.engine.pair_for(who)
            except (OSError, ValueError) as exc:
                self._backend.message.emit("error", f"Couldn't make a code: {exc}")
            self.refresh()
            return

        def done(result):
            if isinstance(result, dict) and result.get("ok") and result.get("pin"):
                self._show_code(result)
            else:
                self._backend.message.emit("error", "The server didn't make a code: " + str(
                    (result or {}).get("error", "no answer") if isinstance(result, dict) else "no answer"))
        self._server("pairing_for", done, who=who)

    @Slot()
    def newPairing(self):
        """A fresh PIN and QR; every paired phone has to pair again."""
        if self._backend.mode != "connected":
            engine = getattr(self._backend, "engine", None)
            if engine is not None:
                engine.new_pairing()
            self.refresh()
            return
        controller = self._backend.controller

        def work():
            server = (controller.snapshot or {}).get("server") or {}
            try:
                return controller.client.manage_sources(server, "pairing_new")
            except Exception as exc:                      # noqa: BLE001 - shown to the user
                return {"ok": False, "error": str(exc)}

        def done(result):
            if isinstance(result, dict) and result.get("token") and result.get("pin"):
                controller.client.token = result["token"]   # this desktop uses the same token
                self._show_code(result)
            else:
                self._set(self._address, self._pin, "The server didn't make a new code: "
                          + str((result or {}).get("error", "no answer")
                                if isinstance(result, dict) else "no answer"))
        self._run(work, done)


    # ── paired devices (this computer's, or the server's) ─────────────────

    def _server(self, action, done, **payload):
        controller = getattr(self._backend, "controller", None)
        if controller is None:
            done({"ok": False, "error": "Not connected to a VizGui server"})
            return

        def work():
            server = (controller.snapshot or {}).get("server") or {}
            try:
                return controller.client.manage_sources(server, action, **payload)
            except Exception as exc:                      # noqa: BLE001 - shown to the user
                return {"ok": False, "error": str(exc) or "No answer from the server"}
        self._run(work, done)

    def _show_devices(self, result):
        entries = result.get("devices") if isinstance(result, dict) and result.get("ok") is True else None
        if entries is None:
            self._devices_error = "Couldn't load the paired devices: " + str(
                (result or {}).get("error", "no answer") if isinstance(result, dict) else "no answer")
        else:
            self._devices = [phone_setup.device_row(e) for e in entries if isinstance(e, dict)]
            self._devices_error = ""
        self.changed.emit()

    @Slot()
    def loadDevices(self):
        if self._backend.mode == "connected":
            self._server("devices_list", self._show_devices)
        else:
            from .. import devices
            self._show_devices({"ok": True, "devices": devices.listing()})

    @Slot(str)
    def removeDevice(self, device_id):
        """Sign one device out (its key stops working at once); the others stay paired."""
        if self._backend.mode == "connected":
            self._server("device_remove", self._show_devices, id=device_id)
            return
        from .. import devices
        try:
            devices.remove(device_id)
        except OSError as exc:
            self._show_devices({"ok": False, "error": f"couldn't save ({exc})"})
            return
        self._show_devices({"ok": True, "devices": devices.listing()})

    @Slot(str, str)
    def setOwner(self, device_id, who):
        """Whose a device is ("": anyone's)."""
        def done(result):
            if not isinstance(result, dict) or result.get("ok") is not True:
                error = result.get("error", "no answer") if isinstance(result, dict) else "no answer"
                self._backend.message.emit("error", f"Couldn't save whose it is: {error}")
            self.loadDevices()
        if self._backend.mode == "connected":
            self._server("device_owner", done, id=device_id, who=who)
            return
        from .. import access
        try:
            done({"ok": access.set_owner(device_id, who), "error": "that device is no longer paired"})
        except (OSError, ValueError) as exc:
            done({"ok": False, "error": str(exc)})

    # ── port and firewall (this computer only) ─────────────────────────────

    @Slot()
    def loadFirewall(self):
        if not self._is_local():
            self._firewall = {"command": "", "text": ""}
            self.changed.emit()
            return
        port = self._port or self._config_port()

        def done(result):
            if isinstance(result, dict):
                self._firewall = result
                self.changed.emit()
        self._run(lambda: phone_setup.firewall_help(port), done)

    @Slot()
    def copyFirewall(self):
        from PySide6.QtGui import QGuiApplication
        if self._firewall["command"]:
            QGuiApplication.clipboard().setText(self._firewall["command"])
            self._backend.message.emit("ok", "Copied the firewall command")

    def setPort(self, port):
        """Standalone: save the port and move the phone page there now."""
        if self._backend.mode == "connected" or phone_setup.port_problem(port):
            return
        port = int(str(port).strip())
        try:
            phone_setup.save_port(port)
        except Exception as exc:                          # noqa: BLE001 - shown to the user
            self._backend.message.emit("error", f"Couldn't save the port: {exc}")
            return
        server = getattr(self._backend, "phone", None)
        if server is not None:
            server.stop()
            self._backend.phone_error = ""
            server.start()
        self.refresh()
        self.loadFirewall()
        self.changed.emit()


class PhoneServer(QObject):
    """Standalone: the phone web server on the configured port, run as the
    classic window runs it. When a VizGui server starts and waits for the
    port, playback here hands over once it's idle (VLC on this PC keeps
    working), and the server takes the phone remote."""
    handedOver = Signal()

    def __init__(self, backend, parent=None, start=None, waiting=None):
        super().__init__(parent)
        self._backend = backend
        self._start = start
        self._waiting = waiting
        self.httpd = None
        self._noted = False
        self._timer = QTimer(self)
        self._timer.setInterval(HANDOFF_POLL_MS)
        self._timer.timeout.connect(self._check_handoff)

    def start(self):
        from .. import config
        web = config.CFG.get("web", {})
        engine = self._backend.engine
        if not web.get("enabled", True) or engine.playback_role != "owner":
            return
        start = self._start
        if start is None:
            from ..webremote import start_web_server as start
        try:
            self.httpd = start(self._backend, int(web.get("port", 8950)))
        except Exception as exc:                          # noqa: BLE001 - e.g. port in use
            self._backend.phone_error = f"Phone remote off: {exc}"
            self._backend.message.emit("warn", self._backend.phone_error)
            return
        self._timer.start()

    def _check_handoff(self):
        engine = self._backend.engine
        if self.httpd is None or engine.playback_role != "owner":
            self._timer.stop()
            return
        port = self.httpd.server_address[1]
        waiting = self._waiting
        if waiting is None:
            from ..server_handoff import waiting
        if not waiting(port):
            return
        if engine.target != "vlc" and (engine._now_path or engine._casting):
            if not self._noted:
                self._noted = True
                self._backend.message.emit(
                    "info", "A VizGui server is waiting to start. It takes over the TV when "
                            "playback here ends.")
            return
        self._timer.stop()
        httpd, self.httpd = self.httpd, None

        def release():
            httpd.shutdown()
            httpd.server_close()
        run_async(release)
        engine.playback_role = "observer"
        self._backend.phone_error = "The phone remote is now served by the VizGui server"
        self._backend.message.emit(
            "info", "The VizGui server started and now controls the TV. Reopen VizGui and "
                    "choose Connect to Server for full control.")
        self.handedOver.emit()

    def stop(self):
        self._timer.stop()
        httpd, self.httpd = self.httpd, None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:                             # noqa: BLE001 - closing anyway
                pass
