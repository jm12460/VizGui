"""The simple settings in the new interface, as data (see ``schema``).

Each entry is one row in Settings: a toggle, a choice or buttons, reading
and writing through the bridge models that already own the value. Rows with
more to them (the TV list, folders, phone pairing, switching to the classic
window) stay hand-built in SettingsPage.qml.
"""
from ..setupflows.phone import port_problem
from .schema import Button, SchemaModel, Setting


STARTUP = (("ask", "Ask each time"), ("connect", "Connect to it"), ("standalone", "Run standalone"))


def build(playback, state, settings, phone=None, setup=None, server=None):
    def restart(changed):
        return Button("Restart now", settings.restart, primary=True, when=changed)
    standalone = lambda: not settings.connected       # noqa: E731 - tiny predicate
    return [
        Setting("server.phone", "server", "Phone remote on this PC",
                "Serves the remote page that phones on your Wi-Fi open.",
                keywords="web page wifi off on",
                get=lambda: settings.phoneEnabled, when=standalone,
                set=lambda on: (settings.setPhoneEnabled(on), phone and phone.refresh())),
        Setting("server.port", "server", "Phone remote port",
                "Phones open this PC's address on this port. A new port applies at once.",
                kind="text", keywords="number 8950 address url",
                get=lambda: str(phone.port) if phone else "", set=lambda v: phone and phone.setPort(v),
                problem=port_problem, placeholder="8950", when=lambda: standalone() and phone is not None),
        Setting("server.share", "server", "Use this PC's VLC from your other devices",
                lambda: settings.shareVlcHelp, keywords="vlc laptop computer screen phone play here share",
                get=lambda: settings.sharesVlc, set=settings.setSharesVlc,
                when=lambda: settings.canShareVlc),
        Setting("server.vlc", "background", "Play VLC on the server computer",
                "Adds a VLC target that opens on the computer running the server. From its next restart.",
                keywords="vlc local tv", get=lambda: setup.serverVlc, set=lambda on: setup.setServerVlc(on),
                when=lambda: setup is not None and (settings.connected or bool(server and server.installed))),
        Setting("server.startup", "background", "When a VizGui server is running",
                "What VizGui does when it starts and finds one.",
                kind="choice", keywords="startup open start connect standalone ask prompt",
                options=tuple(label for _, label in STARTUP),
                get=lambda: [v for v, _ in STARTUP].index(_startup()),
                set=lambda i: _set_startup(STARTUP[i][0])),
        Setting("playback.autonext", "playback", "Play the next episode automatically",
                "Starts the next one when an episode ends.", keywords="autoplay auto-play binge",
                get=lambda: playback.autoNext, set=playback.setAutoNext),
        Setting("library.tmdb", "library", "TMDB key",
                "Free at themoviedb.org (Settings → API). Shows and movies get their real posters, "
                "names and descriptions; only titles are sent.",
                kind="text", secret=True, wide=True, keywords="posters artwork api themoviedb names",
                placeholder="your TMDB API key", get=lambda: setup.tmdbKey if setup else "",
                set=lambda key: setup and setup.setTmdbKey(key), when=lambda: setup is not None),
        Setting("appearance.glass", "appearance", "Glass effects",
                "Soft glow and see-through panels. Turn off on slower computers.",
                keywords="blur transparency performance slow",
                get=lambda: state.glass, set=state.setGlass),
        Setting("appearance.textsize", "appearance", "Text size",
                lambda: ("Restart VizGui to use the new size." if settings.scaleNeedsRestart
                         else "Makes everything bigger or smaller, from the next start."),
                kind="choice", keywords="scale zoom bigger smaller font dpi",
                options=tuple(o["label"] for o in settings.scaleOptions),
                get=lambda: next((o["index"] for o in settings.scaleOptions
                                  if o["label"] == settings.scaleLabel), 0),
                set=settings.setScale, buttons=(restart(lambda: settings.scaleNeedsRestart),)),
        Setting("appearance.backend", "appearance", "Display backend",
                "Native Wayland or X11, for a window that won't draw right. From the next start.",
                kind="choice", keywords="wayland x11 xwayland xcb graphics",
                options=tuple(o["label"] for o in settings.backendOptions),
                get=lambda: settings.backendIndex, set=settings.setBackend,
                buttons=(restart(lambda: settings.backendNeedsRestart),),
                when=_linux_backend),
        Setting("about.updates", "about", "Tell me when a new version is out",
                "Asks GitHub for the latest release once a day. Nothing about you or your setup is sent.",
                keywords="update check github version",
                get=lambda: settings.updateCheck, set=settings.setUpdateCheck),
    ]


def _linux_backend():
    from ..appearance import backend_choice_applies
    return backend_choice_applies()


def _startup():
    from ..appearance import startup_choice
    return startup_choice()


def _set_startup(value):
    from ..appearance import set_startup_choice
    set_startup_choice(value)


def model(playback, state, settings, phone=None, setup=None, server=None, parent=None):
    watch = [playback.changed, state.changed, settings.changed]
    # Rows are read again only after one of these (schema keeps them), so
    # every model a row reads from is listed.
    watch += [m.changed for m in (phone, setup, server) if m is not None]
    return SchemaModel(build(playback, state, settings, phone, setup, server),
                       watch=tuple(watch), parent=parent)
