"""
hspicetool.gui.viewer -- the waveform viewer of HSPICETool (PyQt5 + pyqtgraph).

    from hspicetool.gui.viewer import WaveViewer, main
    v = WaveViewer(); v.open_paths([...]); v.show()
    main(["--demo"])            # standalone window on synthetic demo data
    main(["--demo", "--selftest"])

model.py and compute.py are Qt-free (unit-testable); WaveViewer and main are imported on first use, so
`import hspicetool.gui.viewer.model` does not load Qt.
"""

__all__ = ["WaveViewer", "main"]


def __getattr__(name):
    if name in __all__:
        from . import window
        return getattr(window, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))
