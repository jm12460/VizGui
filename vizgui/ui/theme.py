"""The Qt stylesheet (dark theme) and a small proxy style for check boxes.

Colour notes (WCAG 2.1 AA, checked by tests/test_theme_a11y.py):
- body text needs 4.5:1 against the surface it sits on;
- focus rings and control borders need 3:1 against what's next to them;
- white text sits on ACCENT_BG (5.1:1), not the brighter ACCENT (3.8:1),
  which is kept for lines, progress and focus rings.
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QProxyStyle, QPushButton, QStyle

ACCENT = "#3f7bff"       # progress, focus rings, selected-tab text
ACCENT_BG = "#2d66e3"    # fills behind white text (buttons, selections)
FOCUS = "#8fb0ff"        # focus ring on accent-filled controls

QSS = """
* { font-family: "Inter", "SF Pro Text", "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif; }
QMainWindow, QWidget { background: #0d0f13; color: #e9ebef; font-size: 14px; }

QLabel#title { font-size: 12px; font-weight: 700; color: #7f8794; }
QLabel#status { color: #8b929e; font-size: 12px; }
QLabel#now { color: #f2f4f7; font-size: 15px; font-weight: 600; }
QLabel#dim { color: #8b929e; font-size: 12px; }
QLabel#tvpill { background: #141821; color: #aab1bd; border: 1px solid #242a33;
    border-radius: 13px; padding: 6px 14px; font-size: 12px; font-weight: 600; }
/* Labels and check boxes draw on whatever card they sit in: no dark boxes. */
QLabel, QCheckBox, QRadioButton { background: transparent; }
/* Plain containers inside cards (stack pages, scroll-area bodies) stay transparent too. */
QStackedWidget, QStackedWidget > .QWidget, QScrollArea#flat, QScrollArea#flat > .QWidget,
QScrollArea#flat > .QWidget > .QWidget { background: transparent; }
QLabel#badge { background: #e5484d; color: #ffffff; font-size: 10px; font-weight: 800;
    border-radius: 6px; padding: 3px 8px; }

#card { background: #171a20; border: 1px solid #242a33; border-radius: 16px; }
#divider { background: #2a313c; }

QPushButton {
    background: #232832; color: #e9ebef; border: 1px solid #2d343f;
    border-radius: 11px; padding: 9px 12px; font-size: 14px;
}
QPushButton:hover { background: #2c323e; border-color: #3a4250; }
QPushButton:pressed { background: #353d4b; }
/* keyboard focus: a 2 px ring; padding drops 1 px so the label doesn't move */
QPushButton:focus { border: 2px solid #3f7bff; padding: 8px 11px; }
QPushButton:disabled { color: #565d68; background: #171b22; border-color: #222831; }
QPushButton.accent { background: #2d66e3; border: 1px solid #5a8dff; color: #ffffff; font-weight: 600; }
QPushButton.accent:hover { background: #336de9; }
QPushButton.accent:pressed { background: #2858c8; }
QPushButton.accent:focus { border: 2px solid #c9d9ff; }

#remote { border: 1px solid #2a313c; border-radius: 34px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1b212b, stop:1 #0f131a); }
QPushButton.rkey { background: #1b2029; border: 1px solid #2a313c; }
QPushButton.rkey:hover { background: #262d39; }
QPushButton.rkey:pressed { background: #313a48; }
QPushButton.rkey:focus { border: 2px solid #3f7bff; padding: 8px 11px; }
/* joined rocker: square off the touching edge so the pair reads as one control */
QPushButton.rkey[rocker="top"] { border-bottom-left-radius: 0; border-bottom-right-radius: 0; min-height: 20px; }
QPushButton.rkey[rocker="bottom"] { border-top-left-radius: 0; border-top-right-radius: 0; min-height: 20px; }
QPushButton#power { background: #e5484d; border: 1px solid #f05b60; color: #ffffff;
    border-radius: 23px; font-size: 18px; }
QPushButton#power:hover { background: #f05b60; }
QPushButton#power:focus { border: 2px solid #ffffff; padding: 0; }

QTreeView, QListWidget {
    background: #0f1217; border: 1px solid #242a33; border-radius: 12px;
    padding: 6px; outline: 0;
}
QListView#posters { background: transparent; border: 0; padding: 0; }
QListView#posters:focus { border: 0; }
QTreeView { show-decoration-selected: 1; }   /* selection spans the whole row */
QTreeView::item, QListWidget::item { padding: 8px 8px; color: #d4d9e1; }
QListWidget::item { border-radius: 8px; }    /* search results read as chips */
QTreeView::item:hover, QListWidget::item:hover { background: #1a2029; color: #eef1f5; }
QTreeView::item:selected, QListWidget::item:selected { background: #2d66e3; color: #ffffff; }
QTreeView:focus, QListWidget:focus, QListView:focus { border: 2px solid #3f7bff; padding: 5px; }
/* No expand/collapse arrows: folders toggle on a single click and carry their own
   icon, so the arrow is redundant. image:none drops it on every base style, and
   filling the gutter to match the row keeps selection/hover one clean bar. */
QTreeView::branch { background: transparent; image: none; }
QTreeView::branch:has-children { image: none; }
QTreeView::branch:hover { background: #1a2029; }
QTreeView::branch:selected { background: #2d66e3; }

QComboBox { background: #232832; border: 1px solid #2d343f; border-radius: 9px;
    padding: 5px 10px; min-height: 18px; }
QComboBox:hover { border-color: #3a4250; }
QComboBox:focus { border: 2px solid #3f7bff; padding: 4px 9px; }
QComboBox::drop-down { border: 0; width: 18px; }
QComboBox QAbstractItemView { background: #171a20; border: 1px solid #2d343f;
    border-radius: 8px; selection-background-color: #2d66e3; selection-color: #ffffff; outline: 0; padding: 4px; }
/* Rows drawn here, not by the platform style: Kvantum and others paint their
   own hover (e.g. a purple gradient) over selection-background-color. In a
   drop-down the row under the mouse is the selected one. */
QComboBox QAbstractItemView::item { padding: 6px 8px; border-radius: 6px; color: #d4d9e1; }
QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected { background: #2d66e3; color: #ffffff; }
QComboBox QAbstractItemView::item:disabled { color: #6b7380; }

QLineEdit { background: #0f1217; border: 1px solid #2d343f; border-radius: 9px;
    padding: 7px 10px; color: #e9ebef; }
QLineEdit:focus { border: 2px solid #3f7bff; padding: 6px 9px; }
QCheckBox { spacing: 8px; }
QTabBar::tab:focus { color: #ffffff; text-decoration: underline; }

QProgressBar { background: #0f1217; border: none; border-radius: 4px; }
QProgressBar::chunk { background: #3f7bff; border-radius: 4px; }

QDialog { background: #12151b; }
QToolTip { background: #171a20; color: #e9ebef; border: 1px solid #2d343f; padding: 4px 6px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #2d343f; border-radius: 5px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #3a4250; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #2d343f; border-radius: 5px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: transparent; }
QStatusBar { background: #0f1217; color: #9aa0aa; border-top: 1px solid #242a33; }
QStatusBar::item { border: none; }
/* missing external tools: stays in the status bar until fixed */
QPushButton#missing { background: #3a2f17; color: #f5cf7a; border: 1px solid #6b5420;
    border-radius: 8px; padding: 3px 10px; font-size: 12px; font-weight: 600; }
QPushButton#missing:hover { background: #4a3c1d; border-color: #8a6d2a; }
QPushButton#missing:focus { border: 2px solid #f5cf7a; padding: 2px 9px; }
/* empty-library call to action */
QFrame#empty { background: transparent; }
QLabel#emptyhead { color: #e9ebef; font-size: 16px; font-weight: 600; }
"""


class VizStyle(QProxyStyle):
    """Draws check-box indicators itself, so they look the same on Breeze,
    Windows and Fusion: a visible box when unchecked, an accent tick when
    checked, and a focus ring for keyboard users. Drop-down lists open below
    their box. Everything else is the platform style."""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        # Fusion-like styles open a combo box's list on top of it, with the
        # current item over the box. With little room above, Qt shrank the
        # list to one row behind scroll arrows; a plain list below avoids it.
        if hint == QStyle.SH_ComboBox_Popup:
            return 0
        return super().styleHint(hint, option, widget, returnData)

    def drawPrimitive(self, element, option, painter, widget=None):
        if element != QStyle.PE_IndicatorCheckBox:
            return super().drawPrimitive(element, option, painter, widget)
        r = QRectF(option.rect).adjusted(1.5, 1.5, -1.5, -1.5)
        side = min(r.width(), r.height())
        r = QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side)
        on = bool(option.state & QStyle.State_On)
        enabled = bool(option.state & QStyle.State_Enabled)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_HasFocus:
            painter.setPen(QPen(QColor(ACCENT), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(r.adjusted(-2.5, -2.5, 2.5, 2.5), 6, 6)
        fill = QColor(ACCENT_BG if on else "#0f1217")
        border = QColor("#5a8dff" if on else "#7a8392")   # 3:1+ against the card
        if not enabled:
            fill = QColor("#1b2029" if not on else "#33415e"); border = QColor("#3a4250")
        painter.setPen(QPen(border, 1.2)); painter.setBrush(fill)
        painter.drawRoundedRect(r, 4, 4)
        if on or option.state & QStyle.State_NoChange:
            pen = QPen(QColor("#ffffff" if enabled else "#9aa0aa"), max(1.6, side / 8))
            pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen); painter.setBrush(Qt.NoBrush)
            path = QPainterPath()
            if on:
                path.moveTo(r.left() + side * 0.24, r.top() + side * 0.52)
                path.lineTo(r.left() + side * 0.43, r.top() + side * 0.70)
                path.lineTo(r.left() + side * 0.77, r.top() + side * 0.32)
            else:
                path.moveTo(r.left() + side * 0.27, r.center().y())
                path.lineTo(r.right() - side * 0.27, r.center().y())
            painter.drawPath(path)
        painter.restore()

    def polish(self, target):
        # Like macOS and Windows: buttons and check boxes take focus from Tab,
        # not from a mouse click, so the focus ring means "keyboard is here"
        # and doesn't linger on whatever was last clicked.
        if (isinstance(target, (QPushButton, QCheckBox))
                and target.focusPolicy() == Qt.StrongFocus):
            target.setFocusPolicy(Qt.TabFocus)
        return super().polish(target)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in (QStyle.PM_IndicatorWidth, QStyle.PM_IndicatorHeight):
            return 18
        return super().pixelMetric(metric, option, widget)


def apply_theme(app):
    """The app's look: proxy style first, then the stylesheet on top."""
    style = VizStyle()
    app.setStyle(style)
    app.setStyleSheet(QSS)
    return style
