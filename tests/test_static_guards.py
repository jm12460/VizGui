"""Static guards over the package source: secrets never become process
arguments or environment, and no interpreter source is built from data.
These catch a regression at review time, before any platform test runs."""
import ast
import os

import vizgui

ROOT = os.path.dirname(os.path.abspath(vizgui.__file__))
SECRET_WORDS = ("password", "passwd", "secret", "token", "pin")
SPAWNERS = {"run", "Popen", "call", "check_call", "check_output", "execv", "execvp",
            "execve", "spawnv"}
LAUNCHERS = {"launch_caster", "launch_detached"}      # platforms' process launchers
# A random password for one run of VLC's 127.0.0.1-only HTTP control interface,
# not a user secret. VLC takes it only as an argument or from the user's own
# settings file. (Noted in the security report: another account on the same
# computer can read it in the process list while that VLC runs.)
ALLOWED = {"vlc_run_password"}


def modules():
    for folder, _, files in os.walk(ROOT):
        for name in files:
            if name.endswith(".py"):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as f:
                    yield os.path.relpath(path, ROOT), ast.parse(f.read(), path)


def names_in(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def spawns(call):
    f = call.func
    if isinstance(f, ast.Attribute):
        if f.attr in LAUNCHERS:
            return True
        return (f.attr in SPAWNERS and isinstance(f.value, ast.Name)
                and f.value.id in ("subprocess", "os"))
    return getattr(f, "id", "") in LAUNCHERS


def test_no_secret_reaches_a_process_argv_or_environment():
    hits = []
    for rel, tree in modules():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not spawns(node):
                continue
            # stdin (input=) is the sanctioned channel; argv and env are not.
            exposed = list(node.args) + [k.value for k in node.keywords if k.arg in ("args", "env")]
            for value in exposed:
                bad = [n for n in names_in(value) if any(w in n.lower() for w in SECRET_WORDS)
                       and n not in ALLOWED]
                if bad:
                    hits.append(f"{rel}:{node.lineno} {bad}")
    assert hits == []


def test_powershell_commands_are_fixed_text():
    hits = []
    for rel, tree in modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.List):
                items = node.elts
                for i, item in enumerate(items[:-1]):
                    if isinstance(item, ast.Constant) and item.value in ("-Command", "-c"):
                        nxt = items[i + 1]
                        if not (isinstance(nxt, ast.Constant) and isinstance(nxt.value, str)):
                            hits.append(f"{rel}:{node.lineno}")
    assert hits == []


# ── console programs start hidden on Windows ────────────────────────────────
# From the windowed app (the packaged VizGui.exe) every console program
# (go-chromecast, ffmpeg, ffprobe, git…) opens a console window unless it's
# started with CREATE_NO_WINDOW; the playback poll runs go-chromecast every 3 s,
# so a TV that's set up made a window blink every 3 s. Every process VizGui
# starts outside vizgui/platforms/ (whose modules set their own flags) must pass
# **platforms.no_window(): direct subprocess calls, and calls of an injected
# runner parameter (``run=subprocess.run``, ``popen=...``).
LAUNCH = {"run", "Popen", "call", "check_call", "check_output"}
RUNNER_PARAMS = {"run", "popen"}


def _hidden(call):
    return any(k.arg is None and isinstance(k.value, ast.Call)
               and ast.unparse(k.value.func).endswith("no_window") for k in call.keywords)


def unhidden_launches(tree):
    """[(line, what)] for process launches in ``tree`` without no_window(),
    and for ways around this check (from-imports, os.system/os.popen)."""
    found = []

    def visit(node, runners):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            a = node.args
            runners = runners | ({x.arg for x in a.args + a.kwonlyargs + a.posonlyargs}
                                 & RUNNER_PARAMS)
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            found.append((node.lineno, "from subprocess import (calls would escape this check)"))
        if isinstance(node, ast.Call):
            f = node.func
            what = None
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                if f.value.id == "subprocess" and f.attr in LAUNCH:
                    what = f"subprocess.{f.attr}"
                elif f.value.id == "os" and f.attr in ("system", "popen"):
                    found.append((node.lineno, f"os.{f.attr} (use subprocess)"))
            elif isinstance(f, ast.Name) and f.id in runners:
                what = f"{f.id}() (injected runner)"
            if what and not _hidden(node):
                found.append((node.lineno, what))
        for child in ast.iter_child_nodes(node):
            visit(child, runners)

    visit(tree, frozenset())
    return found


def test_every_process_outside_platforms_starts_without_a_console_window():
    hits = []
    for rel, tree in modules():
        if rel.split(os.sep)[0] == "platforms":
            continue
        hits += [f"{rel}:{line} {what}" for line, what in unhidden_launches(tree)]
    assert hits == [], "pass **platforms.no_window() to these:\n" + "\n".join(hits)


def test_the_console_window_guard_catches_what_it_should():
    bad = ast.parse(
        "import subprocess, os\n"
        "from subprocess import run as r\n"
        "def a():\n    subprocess.run(['gc', 'status'], timeout=5)\n"
        "def b(run=subprocess.run):\n    run(['ffmpeg'])\n"
        "def c(popen=None):\n    popen(['x'])\n"
        "def d():\n    os.system('ffmpeg')\n"
        "f = lambda: subprocess.Popen(['vizgui'])\n")
    assert [line for line, _ in unhidden_launches(bad)] == [2, 4, 6, 8, 10, 11]
    good = ast.parse(
        "import subprocess\nfrom vizgui import platforms\n"
        "def a():\n    subprocess.run(['gc'], timeout=5, **platforms.no_window())\n"
        "def b(run=subprocess.run):\n    run(['ffmpeg'], **platforms.no_window())\n"
        "def c():\n    run = 1\n    return run\n")     # a local named run that isn't called
    assert unhidden_launches(good) == []


def test_no_window_hides_consoles_on_windows_only(monkeypatch):
    import types
    from vizgui.platforms import base
    monkeypatch.setattr(base, "sys", types.SimpleNamespace(platform="win32"))
    assert base.no_window() == {"creationflags": 0x08000000}
    monkeypatch.setattr(base, "sys", types.SimpleNamespace(platform="linux"))
    assert base.no_window() == {}
