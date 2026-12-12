"""
theme.py -- colour themes and the Qt style sheet of HSPICETool.

THEMES['dark'] / THEMES['light'] hold the colour tokens of ICDesigner's darkModern and
lightModern themes (src/shared/themes.js, same key names and values) plus the plot tokens
plotBG, plotFG, plotGrid, cursorA, cursorB. TRACE_COLORS holds 8 trace colours per theme.

Trace colours: every colour has a WCAG contrast ratio >= 3:1 against plotBG (dark: #1F1F1F,
light: #FFFFFF; the ratios are listed next to the palettes), and the 8 colours were chosen so
the smallest pairwise CIE76 colour difference stays large under simulated protanopia,
deuteranopia and tritanopia (Machado et al. 2009, severity 1.0) as well as normal vision.

Qt is imported only inside functions, so `import hspicetool.gui.theme` works without Qt.
"""

__all__ = ["THEMES", "TRACE_COLORS", "qss", "apply", "current", "colors", "toggle", "on_change",
           "trace_color"]

THEMES = {
    "dark": {
        "id": "darkModern", "name": "Dark", "dark": True,
        "titleBar": "#181818", "titleFG": "#CCCCCC", "activityBar": "#181818", "activityFG": "#D7D7D7",
        "activityInactiveFG": "#868686", "activityActiveBorder": "#0078D4", "sidebar": "#181818",
        "sidebarFG": "#CCCCCC",
        "editor": "#1F1F1F", "fg": "#CCCCCC", "dimFG": "#8B8B8B", "border": "#2B2B2B",
        "tabBar": "#181818", "tabActive": "#1F1F1F", "tabInactive": "#181818", "tabActiveFG": "#FFFFFF",
        "tabInactiveFG": "#9D9D9D", "tabActiveBorder": "#0078D4",
        "statusBar": "#181818", "statusFG": "#CCCCCC", "statusAccent": "#0078D4", "statusAccentFG": "#FFFFFF",
        "listSelection": "#04395E", "listHover": "#2A2D2E", "inputBG": "#313131", "inputBorder": "#3C3C3C",
        "focusBorder": "#0078D4",
        "accent": "#0078D4", "buttonBG": "#0078D4", "buttonFG": "#FFFFFF", "secondaryButtonBG": "#313131",
        "secondaryButtonFG": "#CCCCCC",
        "widgetBG": "#202020", "widgetBorder": "#454545",
        "error": "#F14C4C", "warning": "#CCA700", "success": "#89D185", "info": "#3794FF",
        "editorFG": "#CCCCCC", "selection": "#264F78", "lineHighlight": "rgba(255,255,255,0.045)",
        "gutterFG": "#6E7681", "gutterActiveFG": "#CCCCCC",
        "caret": "#AEAFAD", "indentGuide": "rgba(255,255,255,0.07)",
        "canvasDot": "rgba(255,255,255,0.09)", "blockBG": "#252526", "blockHeader": "#2D2D30",
        "blockBorder": "#454545", "pin": "#8B8B8B",
        "wave1": "#4EC9B0", "waveBus": "#4FC1FF", "waveX": "#F14C4C", "waveZ": "#CCA700", "valueFG": "#B5CEA8",
        # plot tokens (HSPICETool)
        "plotBG": "#1F1F1F", "plotFG": "#CCCCCC", "plotGrid": "#3A3A3A",
        "cursorA": "#FFFFFF", "cursorB": "#9E9E9E",
    },
    "light": {
        "id": "lightModern", "name": "Light", "dark": False,
        "titleBar": "#F8F8F8", "titleFG": "#1E1E1E", "activityBar": "#F8F8F8", "activityFG": "#1F1F1F",
        "activityInactiveFG": "#616161", "activityActiveBorder": "#005FB8", "sidebar": "#F8F8F8",
        "sidebarFG": "#3B3B3B",
        "editor": "#FFFFFF", "fg": "#3B3B3B", "dimFG": "#868686", "border": "#E5E5E5",
        "tabBar": "#F8F8F8", "tabActive": "#FFFFFF", "tabInactive": "#F8F8F8", "tabActiveFG": "#3B3B3B",
        "tabInactiveFG": "#868686", "tabActiveBorder": "#005FB8",
        "statusBar": "#F8F8F8", "statusFG": "#3B3B3B", "statusAccent": "#005FB8", "statusAccentFG": "#FFFFFF",
        "listSelection": "#E8E8E8", "listHover": "#F2F2F2", "inputBG": "#FFFFFF", "inputBorder": "#CECECE",
        "focusBorder": "#005FB8",
        "accent": "#005FB8", "buttonBG": "#005FB8", "buttonFG": "#FFFFFF", "secondaryButtonBG": "#E5E5E5",
        "secondaryButtonFG": "#3B3B3B",
        "widgetBG": "#F8F8F8", "widgetBorder": "#C8C8C8",
        "error": "#E51400", "warning": "#BF8803", "success": "#388A34", "info": "#1A85FF",
        "editorFG": "#3B3B3B", "selection": "#ADD6FF", "lineHighlight": "rgba(0,0,0,0.04)",
        "gutterFG": "#6E7681", "gutterActiveFG": "#171184",
        "caret": "#000000", "indentGuide": "rgba(0,0,0,0.1)",
        "canvasDot": "rgba(0,0,0,0.12)", "blockBG": "#FFFFFF", "blockHeader": "#F3F3F3",
        "blockBorder": "#C8C8C8", "pin": "#868686",
        "wave1": "#16825D", "waveBus": "#0451A5", "waveX": "#E51400", "waveZ": "#BF8803", "valueFG": "#098658",
        # plot tokens (HSPICETool)
        "plotBG": "#FFFFFF", "plotFG": "#3B3B3B", "plotGrid": "#E0E0E0",
        "cursorA": "#1F1F1F", "cursorB": "#7A7A7A",
    },
}

# Trace palettes. Contrast ratio against plotBG (WCAG) in the comments; smallest pairwise CIE76 colour
# difference over normal vision and simulated protanopia, deuteranopia and tritanopia (Machado 2009,
# severity 1.0): dark 30.8, light 29.2. Found by a search over an HSL grid with contrast >= 3.3:1.
TRACE_COLORS = {
    "dark": ["#7596F0",   # 5.79:1 blue
             "#E6D819",   # 11.15:1 yellow
             "#00FFEE",   # 12.98:1 cyan
             "#E09185",   # 6.72:1 salmon
             "#CFFF99",   # 14.46:1 light green
             "#CC3385",   # 3.44:1 magenta
             "#A033FF",   # 3.46:1 purple
             "#E61919"],  # 3.55:1 red
    "light": ["#0000F5",  # 9.06:1 blue
              "#800000",  # 10.95:1 maroon
              "#109356",  # 3.94:1 green
              "#CF18DC",  # 4.36:1 magenta
              "#799310",  # 3.50:1 olive
              "#440080",  # 13.48:1 indigo
              "#F500A3",  # 3.88:1 pink
              "#66194C"], # 11.61:1 plum
}

_state = {"name": None}
_callbacks = []

QSS = """
QMainWindow, QDialog, QDockWidget, QWidget {{ background: {editor}; color: {fg}; }}
QWidget:disabled {{ color: {dimFG}; }}
QDockWidget::title {{ background: {sidebar}; color: {titleFG}; padding: 4px 8px; }}
QSplitter::handle {{ background: {border}; }}
QSplitter::handle:horizontal {{ width: 3px; }}
QSplitter::handle:vertical {{ height: 3px; }}
QGroupBox {{ border: 1px solid {widgetBorder}; margin-top: 14px; padding: 6px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {titleFG}; }}
QLabel {{ background: transparent; }}
QLabel#hint {{ color: {dimFG}; font-size: 11px; }}
QLabel#err {{ color: {error}; }}
QLabel#title {{ color: {titleFG}; font-size: 15px; font-weight: bold; }}
QTabWidget::pane {{ border: 1px solid {border}; background: {editor}; top: -1px; }}
QTabBar {{ background: {tabBar}; }}
QTabBar::tab {{ background: {tabInactive}; color: {tabInactiveFG}; padding: 6px 14px; border: none;
    border-top: 1px solid {tabInactive}; border-right: 1px solid {border}; min-width: 60px; }}
QTabBar::tab:selected {{ background: {tabActive}; color: {tabActiveFG}; border-top: 1px solid {tabActiveBorder}; }}
QTabBar::tab:hover:!selected {{ color: {fg}; background: {listHover}; }}
QPushButton {{ background: {buttonBG}; color: {buttonFG}; border: 1px solid {buttonBG}; padding: 4px 14px;
    border-radius: 2px; }}
QPushButton:hover {{ border: 1px solid {focusBorder}; }}
QPushButton:pressed {{ background: {selection}; }}
QPushButton:disabled {{ background: {secondaryButtonBG}; color: {dimFG}; border: 1px solid {secondaryButtonBG}; }}
QPushButton[secondary="true"] {{ background: {secondaryButtonBG}; color: {secondaryButtonFG};
    border: 1px solid {widgetBorder}; }}
QPushButton[secondary="true"]:hover {{ background: {listHover}; }}
QToolButton {{ background: transparent; color: {fg}; border: 1px solid transparent; padding: 3px; border-radius: 2px; }}
QToolButton:hover {{ background: {listHover}; border: 1px solid {widgetBorder}; }}
QToolButton:checked {{ background: {listSelection}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {inputBG}; color: {fg};
    border: 1px solid {inputBorder}; padding: 3px 5px; selection-background-color: {selection}; }}
QLineEdit {{ font-family: "{mono}"; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {focusBorder}; }}
QLineEdit[error="true"] {{ border: 1px solid {error}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {widgetBG}; color: {fg}; border: 1px solid {widgetBorder};
    selection-background-color: {listSelection}; selection-color: {fg}; outline: 0; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: {secondaryButtonBG}; border: none; width: 14px; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 13px; height: 13px; background: {inputBG};
    border: 1px solid {widgetBorder}; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {accent}; border: 1px solid {accent}; }}
QTableWidget, QTableView, QTreeView, QListView {{ background: {editor}; alternate-background-color: {widgetBG};
    color: {fg}; border: 1px solid {border}; gridline-color: {border};
    selection-background-color: {listSelection}; selection-color: {fg}; outline: 0; }}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {{ background: {listHover}; }}
QHeaderView::section {{ background: {sidebar}; color: {titleFG}; border: none;
    border-right: 1px solid {border}; border-bottom: 1px solid {border}; padding: 3px 6px; }}
QTableCornerButton::section {{ background: {sidebar}; border: none; }}
QPlainTextEdit, QTextEdit {{ background: {editor}; color: {editorFG}; border: 1px solid {border};
    font-family: "{mono}"; selection-background-color: {selection}; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {widgetBorder}; min-height: 24px; }}
QScrollBar::handle:horizontal {{ background: {widgetBorder}; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {dimFG}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QMenuBar {{ background: {titleBar}; color: {titleFG}; }}
QMenuBar::item {{ background: transparent; padding: 4px 10px; }}
QMenuBar::item:selected {{ background: {listHover}; }}
QMenu {{ background: {widgetBG}; color: {fg}; border: 1px solid {widgetBorder}; padding: 4px 0; }}
QMenu::item {{ padding: 4px 24px 4px 20px; }}
QMenu::item:selected {{ background: {listSelection}; }}
QMenu::item:disabled {{ color: {dimFG}; }}
QMenu::separator {{ height: 1px; background: {widgetBorder}; margin: 4px 8px; }}
QToolTip {{ background: {widgetBG}; color: {fg}; border: 1px solid {widgetBorder}; padding: 3px; }}
QStatusBar {{ background: {statusBar}; color: {statusFG}; border-top: 1px solid {border}; }}
QStatusBar[error="true"] {{ background: {error}; color: #FFFFFF; }}
QStatusBar QLabel {{ color: {statusFG}; padding: 0 6px; }}
QStatusBar::item {{ border: none; }}
QProgressBar {{ background: {inputBG}; color: {fg}; border: 1px solid {inputBorder}; text-align: center;
    height: 12px; }}
QProgressBar::chunk {{ background: {accent}; }}
"""


def colors(name=None):
    """Colour tokens of a theme (default: the current one), including 'traces'."""
    n = name or current()
    d = dict(THEMES[n])
    d["traces"] = list(TRACE_COLORS[n])
    return d


def trace_color(i, name=None):
    pal = TRACE_COLORS[name or current()]
    return pal[i % len(pal)]


def qss(theme_name, mono_font="Monospace"):
    """The application style sheet of a theme."""
    if theme_name not in THEMES:
        raise KeyError("unknown theme %r (dark or light)" % (theme_name,))
    tokens = {k: v for k, v in THEMES[theme_name].items() if isinstance(v, str)}
    return QSS.format(mono=mono_font.replace('"', ""), **tokens)


def _settings():
    from pyqtgraph.Qt import QtCore
    return QtCore.QSettings("EmbeddedSilicon", "HSPICETool")


def current():
    """Name of the current theme: the one applied last, else the saved one, else 'dark'."""
    if _state["name"]:
        return _state["name"]
    try:
        v = _settings().value("theme", "dark")
    except Exception:                                  # Qt missing or settings unreadable
        v = "dark"
    return v if v in THEMES else "dark"


def on_change(fn):
    """Register fn(theme_name) to be called after every apply()/toggle()."""
    if fn not in _callbacks:
        _callbacks.append(fn)
    return fn


def _first_font(names, fallback):
    from pyqtgraph.Qt import QtGui
    try:
        fams = set(QtGui.QFontDatabase.families())         # Qt 6
    except TypeError:
        fams = set(QtGui.QFontDatabase().families())       # Qt 5
    return next((n for n in names if n in fams), fallback)


def mono_font():
    return _first_font(["Cascadia Code", "Consolas", "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono",
                        "Monospace"], "Monospace")


def apply(app, theme_name=None, persist=True):
    """Fusion style, fonts, style sheet and pyqtgraph colours of a theme; saves the choice."""
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtGui
    name = theme_name if theme_name in THEMES else current()
    app.setStyle("Fusion")
    ui = _first_font(["Segoe UI", "Ubuntu", "Noto Sans", "Cantarell", "DejaVu Sans", "Liberation Sans"],
                     app.font().family())
    font = QtGui.QFont(ui)
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(qss(name, mono_font()))
    c = THEMES[name]
    pg.setConfigOptions(antialias=True, background=c["plotBG"], foreground=c["plotFG"])
    _state["name"] = name
    if persist:
        try:
            s = _settings()
            s.setValue("theme", name)
            s.sync()
        except Exception:
            pass
    for fn in list(_callbacks):
        fn(name)
    return name


def toggle(app, persist=True):
    return apply(app, "light" if current() == "dark" else "dark", persist)
