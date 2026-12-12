"""
style.py -- the viewer's only link to hspicetool/gui/theme.py, plus pens, palettes, fonts and the Qt enum
spellings used by the viewer (kept here so a Qt 6 port is a one-file change).

Every colour the viewer uses comes from theme.colors() through c(); no other viewer module holds a
colour literal. Widgets that restyle on a theme change call subscribe(self.restyle): the callback is
held weakly, so a closed window drops out without an unregister call (theme.on_change has none).
"""
import weakref

import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import theme as _theme

Qt = QtCore.Qt

__all__ = ["c", "name", "palette", "trace_color", "qcolor", "pen", "trace_pen", "contrast_ratio", "subscribe",
           "apply", "toggle", "viewer_qss", "mono_font", "E", "DASH"]


# ============================================================================ enums
def _e(scope, member, owner=Qt):
    """Enum value by its Qt 6 scoped name, falling back to the PyQt5 flat name."""
    sc = getattr(owner, scope, None)
    v = getattr(sc, member, None) if sc is not None else None
    return v if v is not None else getattr(owner, member)


class E(object):
    SolidLine = _e("PenStyle", "SolidLine")
    DashLine = _e("PenStyle", "DashLine")
    DotLine = _e("PenStyle", "DotLine")
    NoPen = _e("PenStyle", "NoPen")
    LeftButton = _e("MouseButton", "LeftButton")
    MiddleButton = _e("MouseButton", "MiddleButton")
    RightButton = _e("MouseButton", "RightButton")
    ControlModifier = _e("KeyboardModifier", "ControlModifier")
    ShiftModifier = _e("KeyboardModifier", "ShiftModifier")
    AltModifier = _e("KeyboardModifier", "AltModifier")
    NoModifier = _e("KeyboardModifier", "NoModifier")
    UserRole = _e("ItemDataRole", "UserRole")
    DisplayRole = _e("ItemDataRole", "DisplayRole")
    ToolTipRole = _e("ItemDataRole", "ToolTipRole")
    ForegroundRole = _e("ItemDataRole", "ForegroundRole")
    BackgroundRole = _e("ItemDataRole", "BackgroundRole")
    DecorationRole = _e("ItemDataRole", "DecorationRole")
    CheckStateRole = _e("ItemDataRole", "CheckStateRole")
    Checked = _e("CheckState", "Checked")
    Unchecked = _e("CheckState", "Unchecked")
    Vertical = _e("Orientation", "Vertical")
    Horizontal = _e("Orientation", "Horizontal")
    AlignLeft = _e("AlignmentFlag", "AlignLeft")
    AlignRight = _e("AlignmentFlag", "AlignRight")
    AlignCenter = _e("AlignmentFlag", "AlignCenter")
    AlignVCenter = _e("AlignmentFlag", "AlignVCenter")
    AlignTop = _e("AlignmentFlag", "AlignTop")
    ItemIsEnabled = _e("ItemFlag", "ItemIsEnabled")
    ItemIsSelectable = _e("ItemFlag", "ItemIsSelectable")
    ItemIsDragEnabled = _e("ItemFlag", "ItemIsDragEnabled")
    ItemIsUserCheckable = _e("ItemFlag", "ItemIsUserCheckable")
    ItemIsEditable = _e("ItemFlag", "ItemIsEditable")
    CustomContextMenu = _e("ContextMenuPolicy", "CustomContextMenu")
    LeftDockWidgetArea = _e("DockWidgetArea", "LeftDockWidgetArea")
    BottomDockWidgetArea = _e("DockWidgetArea", "BottomDockWidgetArea")
    RightDockWidgetArea = _e("DockWidgetArea", "RightDockWidgetArea")
    ScrollBarAlwaysOff = _e("ScrollBarPolicy", "ScrollBarAlwaysOff")
    CopyAction = _e("DropAction", "CopyAction")
    WA_DeleteOnClose = _e("WidgetAttribute", "WA_DeleteOnClose")
    WA_TransparentForMouseEvents = _e("WidgetAttribute", "WA_TransparentForMouseEvents")
    PointingHandCursor = _e("CursorShape", "PointingHandCursor")
    SplitHCursor = _e("CursorShape", "SplitHCursor")
    Key_Up = _e("Key", "Key_Up")
    Key_Down = _e("Key", "Key_Down")
    Key_Escape = _e("Key", "Key_Escape")
    Key_Return = _e("Key", "Key_Return")
    Key_Enter = _e("Key", "Key_Enter")
    Key_Tab = _e("Key", "Key_Tab")
    Antialiasing = _e("RenderHint", "Antialiasing", QtGui.QPainter)
    SelectRows = _e("SelectionBehavior", "SelectRows", QtWidgets.QAbstractItemView)
    ExtendedSelection = _e("SelectionMode", "ExtendedSelection", QtWidgets.QAbstractItemView)
    SingleSelection = _e("SelectionMode", "SingleSelection", QtWidgets.QAbstractItemView)
    NoEditTriggers = _e("EditTrigger", "NoEditTriggers", QtWidgets.QAbstractItemView)
    DragOnly = _e("DragDropMode", "DragOnly", QtWidgets.QAbstractItemView)
    ResizeToContents = _e("ResizeMode", "ResizeToContents", QtWidgets.QHeaderView)
    Stretch = _e("ResizeMode", "Stretch", QtWidgets.QHeaderView)
    Interactive = _e("ResizeMode", "Interactive", QtWidgets.QHeaderView)
    ShowIndicator = _e("ChildIndicatorPolicy", "ShowIndicator", QtWidgets.QTreeWidgetItem)
    Expanding = _e("Policy", "Expanding", QtWidgets.QSizePolicy)
    Preferred = _e("Policy", "Preferred", QtWidgets.QSizePolicy)
    Fixed = _e("Policy", "Fixed", QtWidgets.QSizePolicy)
    Ignored = _e("Policy", "Ignored", QtWidgets.QSizePolicy)
    InstantPopup = _e("ToolButtonPopupMode", "InstantPopup", QtWidgets.QToolButton)
    TextBesideIcon = _e("ToolButtonStyle", "ToolButtonTextBesideIcon")
    TextOnly = _e("ToolButtonStyle", "ToolButtonTextOnly")
    Ok = _e("StandardButton", "Ok", QtWidgets.QDialogButtonBox)
    Cancel = _e("StandardButton", "Cancel", QtWidgets.QDialogButtonBox)
    Close = _e("StandardButton", "Close", QtWidgets.QDialogButtonBox)
    Reset = _e("StandardButton", "Reset", QtWidgets.QDialogButtonBox)
    Apply = _e("StandardButton", "Apply", QtWidgets.QDialogButtonBox)
    ApplicationShortcut = _e("ShortcutContext", "ApplicationShortcut")
    WindowShortcut = _e("ShortcutContext", "WindowShortcut")
    WidgetWithChildrenShortcut = _e("ShortcutContext", "WidgetWithChildrenShortcut")
    QueuedConnection = _e("ConnectionType", "QueuedConnection")
    ARGB32 = _e("Format", "Format_ARGB32", QtGui.QImage)
    FindBackward = _e("FindFlag", "FindBackward", QtGui.QTextDocument)
    NoWrap = _e("LineWrapMode", "NoWrap", QtWidgets.QPlainTextEdit)
    MoveEnd = _e("MoveOperation", "End", QtGui.QTextCursor)
    MoveStart = _e("MoveOperation", "Start", QtGui.QTextCursor)
    LineUnderCursor = _e("SelectionType", "LineUnderCursor", QtGui.QTextCursor)
    DialogAccepted = _e("DialogCode", "Accepted", QtWidgets.QDialog)
    KeyPress = _e("Type", "KeyPress", QtCore.QEvent)
    TabRightSide = _e("ButtonPosition", "RightSide", QtWidgets.QTabBar)
    CaseInsensitive = _e("CaseSensitivity", "CaseInsensitive")
    PopupCompletion = _e("CompletionMode", "PopupCompletion", QtWidgets.QCompleter)


QShortcut = getattr(QtWidgets, "QShortcut", None) or getattr(QtGui, "QShortcut")
QAction = getattr(QtWidgets, "QAction", None) or getattr(QtGui, "QAction")


def shortcut(seq, parent, slot, context=None):
    sc = QShortcut(QtGui.QKeySequence(seq), parent)
    sc.setContext(E.WindowShortcut if context is None else context)
    sc.activated.connect(slot)
    return sc


def exec_(obj, *args):
    """exec()/exec_() shim (menus, dialogs, the application)."""
    fn = getattr(obj, "exec_", None) or getattr(obj, "exec")
    return fn(*args)


DASH = {"solid": E.SolidLine, "dashed": E.DashLine, "dotted": E.DotLine}


# ============================================================================ colours
def name():
    """Current theme name ('dark' or 'light')."""
    return _theme.current()


def c(token=None):
    """Colour tokens of the current theme (dict), or one token."""
    d = _theme.colors()
    return d if token is None else d[token]


def palette():
    """The 8 trace colours of the current theme."""
    return list(_theme.colors()["traces"])


def trace_color(slot):
    pal = palette()
    return pal[int(slot) % len(pal)]


def qcolor(color, alpha=None):
    q = QtGui.QColor(color)
    if alpha is not None:
        q.setAlphaF(float(alpha))
    return q


def pen(color, width=1.0, dash="solid", alpha=None, cosmetic=True):
    p = QtGui.QPen(qcolor(color, alpha))
    p.setWidthF(float(width))
    p.setStyle(DASH.get(dash, E.SolidLine))
    p.setCosmetic(cosmetic)
    return p


def trace_pen(trace, slot=None, alpha=None, width=None, highlight=False):
    """Pen of a trace (model.Trace) for colour slot `slot` (default: its first): custom colour or palette slot,
    dash from the style or from the slot (8-15 dashed, 16-23 dotted)."""
    from .model import slot_dash
    s = trace.slots[0] if (slot is None and trace.slots) else (slot or 0)
    col = trace.color or trace_color(s)
    dash = slot_dash(s) if trace.dash == "auto" else trace.dash
    w = trace.width if width is None else width
    if highlight:
        w = w + 1.0
    return pen(col, w, dash, alpha)


def _lin(ch):
    ch = ch / 255.0
    return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4


def luminance(color):
    q = QtGui.QColor(color)
    return 0.2126 * _lin(q.red()) + 0.7152 * _lin(q.green()) + 0.0722 * _lin(q.blue())


def contrast_ratio(a, b):
    """WCAG 2 contrast ratio of two colours (1 … 21)."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ============================================================================ change notification
_listeners = []
_hooked = [False]


def _dispatch(theme_name):
    alive = []
    for ref in list(_listeners):
        fn = ref()
        if fn is None:
            continue
        alive.append(ref)
        try:
            fn()
        except RuntimeError:            # the wrapped Qt object was deleted
            continue
    _listeners[:] = alive


def subscribe(method):
    """Call method() after every theme change; held through a weak reference."""
    if not _hooked[0]:
        _theme.on_change(_dispatch)
        _hooked[0] = True
    try:
        ref = weakref.WeakMethod(method)
    except TypeError:
        ref = weakref.ref(method)
    _listeners.append(ref)


def apply(app, theme_name=None, persist=True):
    return _theme.apply(app, theme_name, persist)


def toggle(app, persist=True):
    return _theme.toggle(app, persist)


def mono_font():
    return _theme.mono_font() if hasattr(_theme, "mono_font") else "Monospace"


# ============================================================================ viewer style sheet
_VIEWER_QSS = """
QLabel#calcError {{ color: {error}; }}
QLabel#calcOk {{ color: {dimFG}; }}
QLabel#emptyHint {{ color: {dimFG}; font-size: 13px; }}
QLabel#cursorHeader {{ color: {fg}; font-family: "{mono}"; padding: 1px 6px; }}
QLabel#readout {{ color: {fg}; font-family: "{mono}"; background: {widgetBG}; border: 1px solid {widgetBorder};
    padding: 4px 8px; }}
QLabel#busy {{ color: {warning}; }}
QFrame#chipBar {{ background: transparent; }}
QWidget#dropBand {{ border: 1px dashed {dimFG}; }}
QWidget#dropBand[hot="true"] {{ border: 1px dashed {accent}; background: {listHover}; }}
QTreeWidget#traceTable::item {{ padding: 1px 2px; }}
QLineEdit#calc {{ font-family: "{mono}"; }}
"""


def viewer_qss():
    tokens = dict((k, v) for k, v in c().items() if isinstance(v, str))
    return _VIEWER_QSS.format(mono=mono_font().replace('"', ""), **tokens)


def status_colors():
    """(pass, fail, warn) cell tints for the Measures tab: the theme's success/error/warning at low alpha."""
    return qcolor(c("success"), 0.28), qcolor(c("error"), 0.28), qcolor(c("warning"), 0.28)


def font(px=12, mono=False, bold=False):
    f = QtGui.QFont(mono_font()) if mono else QtGui.QFont()
    f.setPixelSize(int(px))
    f.setBold(bool(bold))
    return f


def configure_pyqtgraph():
    """Library defaults the viewer relies on (antialiasing is set per curve: on only for short traces)."""
    pg.setConfigOptions(antialias=False, background=c("plotBG"), foreground=c("plotFG"))
