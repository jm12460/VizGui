# PyInstaller spec for the Windows build: a windowed VizGui.exe in a folder
# (dist/VizGui). Run from the repository root:
#   pyinstaller packaging/windows/vizgui.spec
# The workflow then adds ffmpeg and go-chromecast under dist/VizGui/tools and
# wraps the folder with Inno Setup (vizgui.iss).
import os
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))

hidden = collect_submodules("vizgui")
# The QML interface's icons are SVG (Qt's svg image plugin) and it loads
# Qt Quick modules at run time, which a static import scan can't see.
hidden += ["PySide6.QtSvg", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQuickControls2"]
try:                                   # optional: Google TV / Android TV keys
    hidden += collect_submodules("androidtvremote2")
except Exception:
    pass

a = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "vizgui", "remote.html"), "vizgui"),
           (os.path.join(ROOT, "vizgui", "icon.png"), "vizgui"),
           (os.path.join(ROOT, "vizgui", "qml"), os.path.join("vizgui", "qml"))],
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.Qt3DCore", "PySide6.QtMultimedia",     # QtQml/QtQuick: the new interface
              # qrcode pulls in Pillow for image output; VizGui only reads the
              # QR's module matrix (qmlbridge/phone.py, ui/mainwindow.py).
              "PIL"],
    noarchive=False,
)

# ── Keep only the Qt Quick parts VizGui loads ─────────────────────────────
# PyInstaller bundles every QML module (and its Qt DLLs) once QtQml is
# imported, because it can't tell which ones the .qml files use: 3D,
# WebEngine, PDF, multimedia, charts, every Controls style... The interface
# imports only QtQuick, QtQuick.Controls.Basic, QtQuick.Layouts,
# QtQuick.Shapes and QtQuick.Effects (and what those import in turn). The
# workflow's smoke test fails the build if this cuts something it needs.
import re

KEEP_QUICK = {"Controls", "Layouts", "Shapes", "Effects", "Templates", "Window"}
KEEP_STYLES = {"Basic", "impl"}
UNUSED_QT = re.compile(
    r"Qt6(3D|Quick3D|WebEngine|WebView|WebChannel|WebSockets|Pdf|VirtualKeyboard|"
    r"Multimedia|SpatialAudio|Charts|DataVisualization|Graphs|Location|Positioning|"
    r"Sensors|RemoteObjects|Scxml|StateMachine|TextToSpeech|Bluetooth|Nfc|SerialPort|"
    r"SerialBus|Designer|Help|UiTools|QuickParticles|QuickTimeline|Lottie|HttpServer|"
    r"QuickDialogs2|LabsAnimation|LabsFolderListModel|LabsPlatform|LabsQmlModels|"
    r"LabsSettings|LabsSharedImage|LabsWavefrontMesh|LabsStyleKit|QuickVectorImage|CanvasPainter|"
    r"Protobuf|Grpc|ShaderTools|"
    # Controls styles other than Basic (their QML plugins are dropped below)
    r"QuickControls2(Fusion|Material|Universal|Imagine|FluentWinUI3|WindowsStyle|MacOSStyle|IOSStyle)"
    r"(StyleImpl|Impl)?)",
    re.I)


def needed(dest):
    path = dest.replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    if UNUSED_QT.match(name):
        return False
    if not path.startswith("PySide6/") or "/qml/" not in path:
        return True                      # VizGui's own files (vizgui/qml/...) and non-QML
    parts = path.split("/qml/", 1)[1].split("/")
    if len(parts) == 1:
        return True                      # files directly in qml/
    if parts[0] == "QtQml":
        return True
    if parts[0] != "QtQuick":
        return False                     # QtQuick3D, QtWebEngine, QtMultimedia, Qt5Compat...
    if len(parts) == 2:
        return True                      # QtQuick's own qmldir and plugin
    if parts[1] not in KEEP_QUICK:
        return False                     # Dialogs, Pdf, Particles, VirtualKeyboard...
    if parts[1] == "Controls" and len(parts) > 3:
        return parts[2] in KEEP_STYLES   # Basic only, not Fusion/Material/Universal/...
    return True


before = len(a.datas) + len(a.binaries)
a.datas = [entry for entry in a.datas if needed(entry[0])]
a.binaries = [entry for entry in a.binaries if needed(entry[0])]
print(f"vizgui.spec: dropped {before - len(a.datas) - len(a.binaries)} unused Qt files")

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="VizGui",
          icon=os.path.join(SPECPATH, "vizgui.ico"),   # made by the workflow from the PNG
          console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="VizGui")
