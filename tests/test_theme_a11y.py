"""Contrast and phone markup checks (beta readiness P1-8, P1-10).

Colours are read from the real stylesheet and page, so a later colour change
that drops below WCAG 2.1 AA fails here. AA: 4.5:1 for normal text, 3:1 for
focus rings, control borders and icons.
"""
from html.parser import HTMLParser
from pathlib import Path
import re

from vizgui.ui import theme

PAGE = (Path(__file__).resolve().parents[1] / "vizgui" / "remote.html").read_text()


def luminance(hex_colour):
    hex_colour = hex_colour.lstrip("#")
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def qss(selector, prop):
    """The value of ``prop`` in the stylesheet rule for exactly ``selector``."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", theme.QSS)
    assert m, selector
    v = re.search(r"(?:^|[;\s])" + re.escape(prop) + r"\s*:\s*(#[0-9a-fA-F]{6})", m.group(1))
    assert v, (selector, prop)
    return v.group(1)


WINDOW = qss("QMainWindow, QWidget", "background")
CARD = qss("#card", "background")


def test_desktop_secondary_text_passes_aa_on_cards_and_window():
    dim = qss("QLabel#dim", "color")
    assert contrast(dim, CARD) >= 4.5         # was #6f7682: 3.81:1
    assert contrast(dim, WINDOW) >= 4.5
    for sel in ("QLabel#status", "QLabel#title"):
        assert contrast(qss(sel, "color"), CARD) >= 4.5, sel


def test_white_text_on_accent_fills_passes_aa():
    for sel in ("QPushButton.accent", "QPushButton.accent:hover", "QPushButton.accent:pressed",
                "QTreeView::item:selected, QListWidget::item:selected",
                "QComboBox QAbstractItemView::item:hover,\n"
                "QComboBox QAbstractItemView::item:selected"):
        assert contrast("#ffffff", qss(sel, "background")) >= 4.5, sel   # was 3.83:1


def test_drop_down_rows_are_readable():
    # The rows are drawn by the stylesheet (not Kvantum's purple hover), so
    # their colours must hold up against the list's own background.
    popup = qss("QComboBox QAbstractItemView", "background")
    assert contrast(qss("QComboBox QAbstractItemView::item", "color"), popup) >= 4.5
    # Unavailable targets are disabled: dimmer, but still legible (3:1).
    assert contrast(qss("QComboBox QAbstractItemView::item:disabled", "color"), popup) >= 3


def test_desktop_focus_rings_are_visible_against_their_surroundings():
    ring = re.search(r"QPushButton:focus\s*\{\s*border:\s*2px solid (#[0-9a-fA-F]{6})", theme.QSS).group(1)
    button = qss("QPushButton", "background")
    assert contrast(ring, button) >= 3 and contrast(ring, CARD) >= 3 and contrast(ring, WINDOW) >= 3
    accent_ring = re.search(r"QPushButton\.accent:focus\s*\{[^}]*?(#[0-9a-fA-F]{6})", theme.QSS).group(1)
    assert contrast(accent_ring, qss("QPushButton.accent", "background")) >= 3
    for sel in ("QComboBox:focus", "QLineEdit:focus", "QPushButton.rkey:focus",
                "QTreeView:focus, QListWidget:focus, QListView:focus"):
        assert re.search(re.escape(sel) + r"\s*\{[^}]*border:\s*2px solid #3f7bff", theme.QSS), sel


def css_var(name):
    return re.search(r"--" + name + r":(#[0-9a-fA-F]{6})", PAGE).group(1)


def test_phone_text_colours_pass_aa():
    bg, card, dim = css_var("bg"), css_var("card"), css_var("dim")
    assert contrast(dim, bg) >= 4.5 and contrast(dim, card) >= 4.5
    # Accent fills (orange) carry dark ink, as in the desktop's new interface.
    assert contrast(css_var("acink"), css_var("acbg")) >= 4.5    # buttons, chips
    assert "button.ac{background:var(--acbg);border-color:var(--acbg);color:var(--acink)" in PAGE
    ok = PAGE.split(".dpad .ok{")[1].split("}")[0]             # the white OK key
    colors = dict(re.findall(r"(background|color):(#[0-9a-fA-F]{6})", ok))
    assert contrast(colors["color"], colors["background"]) >= 4.5
    assert "::placeholder{color:var(--dim)" in PAGE              # default grey was 3.8:1
    banner = re.search(r"#conn\{[^}]*background:(#[0-9a-f]{6});color:(#[0-9a-f]{6})", PAGE)
    assert contrast(banner.group(2), banner.group(1)) >= 4.5
    assert contrast(css_var("focus"), bg) >= 3 and contrast(css_var("focus"), css_var("btn")) >= 3


class _Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.buttons, self.fields, self.labels = [], [], [], set()
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("name") == "viewport":
            self.meta = a
        if tag == "label" and a.get("for"):
            self.labels.add(a["for"])
        if tag in ("input", "select"):
            self.fields.append(a)
        if tag == "button":
            self.stack.append([a, ""])
        if tag == "svg" and self.stack:
            self.stack[-1][0].setdefault("_svg", "1")

    def handle_data(self, data):
        if self.stack:
            self.stack[-1][1] += data

    def handle_endtag(self, tag):
        if tag == "button" and self.stack:
            self.buttons.append(self.stack.pop())


def parsed():
    p = _Controls()
    p.feed(PAGE)
    return p


def test_phone_allows_pinch_zoom():
    content = parsed().meta["content"]
    assert "user-scalable=no" not in content and "maximum-scale" not in content


def test_every_icon_only_button_has_an_accessible_name():
    unnamed = []
    for attrs, text in parsed().buttons:
        readable = re.search(r"[A-Za-z]{2,}", text)
        if not readable and not attrs.get("aria-label") and attrs.get("aria-hidden") != "true":
            unnamed.append(attrs.get("id") or attrs.get("onclick") or attrs.get("class"))
    assert unnamed == []
    # buttons built in JavaScript
    assert "x.setAttribute('aria-label','Forget '" in PAGE
    assert "setAttribute('aria-label',n.state==='PLAYING'?'Pause':'Play')" in PAGE


def test_every_field_has_a_label():
    p = parsed()
    missing = [f.get("id") for f in p.fields
               if f.get("type") != "hidden" and not f.get("aria-label") and f.get("id") not in p.labels]
    assert missing == []


def test_small_touch_controls_are_at_least_44px():
    for rule in ("select{", "#seasons button{", ".trow>button{", "#gear{", "#dclose{", "#cont{",
                 ".lsrch button{"):
        body = PAGE.split(rule, 1)[1].split("}", 1)[0]
        assert "min-height:44px" in body, rule


def test_status_messages_are_announced():
    assert '<div id="conn" role="status" aria-live="polite">' in PAGE
    assert '<div id="toast" role="status" aria-live="polite">' in PAGE
    assert '<div id="pinmsg" role="alert">' in PAGE
    assert ":focus-visible{outline:2px solid var(--focus)" in PAGE


def test_user_facing_name_is_vizgui():
    assert "<title>VizGui remote</title>" in PAGE
    assert "viz remote" not in PAGE and "the viz app" not in PAGE
