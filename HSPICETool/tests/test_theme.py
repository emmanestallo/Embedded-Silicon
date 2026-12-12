"""Tests of hspicetool.gui.theme: colour tokens, trace contrast, style sheets in an offscreen Qt."""
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool.gui import theme as T  # noqa: E402

THEMES_JS = os.path.join(HERE, os.pardir, os.pardir, "ICDesigner", "src", "shared", "themes.js")


def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hexcol):
    h = hexcol.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class Tokens(unittest.TestCase):
    def test_trace_contrast_and_count(self):
        for name in ("dark", "light"):
            pal = T.TRACE_COLORS[name]
            self.assertEqual(len(pal), 8)
            self.assertEqual(len(set(pal)), 8)
            bg = T.THEMES[name]["plotBG"]
            for c in pal + [T.THEMES[name]["cursorA"], T.THEMES[name]["cursorB"]]:
                self.assertGreaterEqual(contrast(c, bg), 3.0, (name, c, contrast(c, bg)))

    def test_tokens_match_icdesigner(self):
        if not os.path.isfile(THEMES_JS):
            self.skipTest("ICDesigner themes.js not found; token copy not compared")
        with open(THEMES_JS, encoding="utf-8") as fh:
            js = fh.read()
        for ours, theirs in (("dark", "darkModern"), ("light", "lightModern")):
            block = js[js.index("  %s: {" % theirs):]
            block = block[:block.index("\n  },")]
            pairs = dict(re.findall(r"(\w+): '([^']*)'", block))
            self.assertTrue(len(pairs) > 40)
            for k, v in pairs.items():
                self.assertEqual(T.THEMES[ours].get(k), v, (ours, k))
            for k in ("plotBG", "plotFG", "plotGrid", "cursorA", "cursorB"):
                self.assertIn(k, T.THEMES[ours])

    def test_qss_text(self):
        for name in ("dark", "light"):
            q = T.qss(name, "DejaVu Sans Mono")
            self.assertEqual(q.count("{"), q.count("}"))
            self.assertNotIn("{editor}", q)
            for sel in ("QMainWindow", "QTabBar::tab", 'QPushButton[secondary="true"]', 'QLineEdit[error="true"]',
                        "QComboBox QAbstractItemView", "QSpinBox", "QCheckBox", "QRadioButton", "QTableView",
                        "QTreeView", "QHeaderView::section", "QPlainTextEdit", "QSplitter", "QScrollBar:vertical",
                        "QScrollBar:horizontal", "QMenuBar", "QMenu", "QToolTip", "QStatusBar", "QGroupBox",
                        "QLabel#hint", "QLabel#err", "QLabel#title", "QProgressBar", "QDockWidget", "QDialog",
                        "QToolButton"):
                self.assertIn(sel, q, sel)
        with self.assertRaises(KeyError):
            T.qss("blue")


class Offscreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: F401
        except Exception as e:                                   # Qt or pyqtgraph missing
            raise unittest.SkipTest("Qt not importable (%s)" % e)
        cls.QtCore, cls.QtWidgets = QtCore, QtWidgets
        cls._td = tempfile.TemporaryDirectory(prefix="hsp qt ")
        fmt = QtCore.QSettings.Format.IniFormat if hasattr(QtCore.QSettings, "Format") else QtCore.QSettings.IniFormat
        scope = QtCore.QSettings.Scope.UserScope if hasattr(QtCore.QSettings, "Scope") else QtCore.QSettings.UserScope
        QtCore.QSettings.setDefaultFormat(fmt)
        QtCore.QSettings.setPath(fmt, scope, cls._td.name)       # never touch the engineer's settings
        cls.messages = []

        def handler(mode, context, message):
            cls.messages.append(str(message))
        QtCore.qInstallMessageHandler(handler)
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.QtCore.qInstallMessageHandler(None)
        cls._td.cleanup()

    def sample(self):
        QtWidgets = self.QtWidgets
        w = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(central)
        for cls in (QtWidgets.QPushButton, QtWidgets.QLineEdit, QtWidgets.QComboBox, QtWidgets.QCheckBox,
                    QtWidgets.QTableWidget, QtWidgets.QPlainTextEdit, QtWidgets.QProgressBar):
            lay.addWidget(cls())
        lay.addStretch(1)
        w.setCentralWidget(central)
        w.resize(400, 600)
        w.show()
        self.app.processEvents()
        img = w.grab().toImage()
        col = img.pixelColor(img.width() - 3, img.height() - 30)
        w.close()
        return col.name().upper()

    def test_apply_both_themes(self):
        changed = []
        T.on_change(changed.append)
        for name in ("dark", "light"):
            del self.messages[:]
            self.assertEqual(T.apply(self.app, name), name)
            self.app.processEvents()
            bad = [m for m in self.messages if re.search(r"(?i)style ?sheet|unknown property|parse", m)]
            self.assertEqual(bad, [], bad)
            self.assertEqual(self.sample(), T.THEMES[name]["editor"].upper())
            self.assertEqual(T.current(), name)
            self.assertEqual(T.colors()["plotBG"], T.THEMES[name]["plotBG"])
        self.assertEqual(changed[-2:], ["dark", "light"])
        self.assertEqual(T.toggle(self.app), "dark")
        s = self.QtCore.QSettings("EmbeddedSilicon", "HSPICETool")
        self.assertEqual(s.value("theme"), "dark")


if __name__ == "__main__":
    unittest.main()
