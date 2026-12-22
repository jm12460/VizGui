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
              "PySide6.Qt3DCore", "PySide6.QtMultimedia"],    # QtQml/QtQuick: the new interface
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="VizGui",
          icon=os.path.join(SPECPATH, "vizgui.ico"),   # made by the workflow from the PNG
          console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="VizGui")
