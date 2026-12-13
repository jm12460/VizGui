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
# VLC_PW is a fixed, published constant for VLC's 127.0.0.1-only HTTP control
# interface, not a user secret. (Noted in the security report: any local user
# can control VizGui's VLC; out of scope for the SMB work.)
ALLOWED = {"VLC_PW"}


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
