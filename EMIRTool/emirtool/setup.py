"""
setup.py -- the setup data model and its JSON file (no Qt).

One JSON file, by default `emirtool.json` in the current directory. The top-level key `extraction` holds stage 1
(parasitic extraction); later stages add their own keys. Keys this version does not know, at the top level and
inside `extraction`, are kept and written back. The work directory is absolute in memory; in the file it is relative
to the setup file when it lies under the file's directory. Saving is atomic (temporary file + rename).

Every value is text exactly as typed, because it goes to the command line as typed (`10e-15` stays `10e-15`).
"""
import itertools
import json
import os
from collections import OrderedDict
from dataclasses import dataclass, field, fields

from . import xcalibre as X

__all__ = ["SCHEMA_VERSION", "SETUP_NAME", "SetupError", "Extraction", "Setup", "default_setup_path",
           "atomic_write_text"]

SCHEMA_VERSION = 1
SETUP_NAME = "emirtool.json"
_tmp_ids = itertools.count(1)


class SetupError(Exception):
    """The setup file cannot be read or written; the message names the file and the problem."""


# ======================================================================== helpers
def atomic_write_text(path, text):
    """Write text (UTF-8, LF) to path via a temporary file in the same directory and an atomic rename.

    An existing file keeps its permission bits; a new one gets the usual ones (umask), so that a file
    written for a flow stays readable for the group as a hand-made one is."""
    path = os.path.abspath(str(path))
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.%d.%d.tmp" % (os.path.basename(path), os.getpid(), next(_tmp_ids)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, os.stat(path).st_mode & 0o777)
        except OSError:
            pass                                     # no file yet, or a file system without permission bits
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def default_setup_path(directory=None):
    return os.path.join(os.path.abspath(str(directory or os.getcwd())), SETUP_NAME)


def _rel(path, base):
    """path relative to base when it lies under base ('.' for base itself), absolute otherwise."""
    p, b = os.path.abspath(path), os.path.abspath(base)
    try:
        if os.path.commonpath([p, b]) == b:
            return os.path.relpath(p, b).replace(os.sep, "/")
    except ValueError:
        pass
    return p


def _text(v, key, default):
    if v is None:
        return default
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):      # a hand-edited file: "temp": 125
        return repr(v)
    raise SetupError("%s must be text, got %s" % (key, type(v).__name__))


def _table(v, key):
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise SetupError("%s must be a JSON object, got %s" % (key, type(v).__name__))
    return v


# ======================================================================== records
def _all_steps(value):
    return lambda: OrderedDict((s, value) for s in X.STEPS)


@dataclass
class Extraction:
    """Fields of the extraction stage. Texts as typed; file fields may hold {cell} and {lib}."""
    workdir: str = field(default_factory=os.getcwd)       # the commands are started here; absolute in memory
    xcalibre: str = X.DEFAULT_COMMAND                     # command line (shlex): name, full path or wrapper
    lib: str = X.field_default("lib")
    cell: str = X.field_default("cell")
    schematic_view: str = X.field_default("schematic_view")
    layout_view: str = X.field_default("layout_view")
    cdl_file: str = X.field_default("cdl_file")
    gds_file: str = X.field_default("gds_file")
    mode: str = X.field_default("mode")
    res: str = X.field_default("res")
    cap: str = X.field_default("cap")
    corner: str = X.field_default("corner")
    temp: str = X.field_default("temp")
    inc: str = X.field_default("inc")
    cfg_file: str = X.field_default("cfg_file")
    lpe_output: str = ""                                  # path or glob of the extracted netlist; unknown
    extra_args: dict = field(default_factory=_all_steps(""))      # step -> further arguments (shlex)
    steps: dict = field(default_factory=_all_steps(True))         # step -> selected
    cfg: list = field(default_factory=X.cfg_defaults)             # [[key, value], ...] in file order
    cfg_written_sha256: str = ""                          # of the last cfg text this tool wrote

    def to_json(self, base_dir):
        d = OrderedDict()
        for f in fields(self):
            d[f.name] = getattr(self, f.name)
        d["workdir"] = _rel(self.workdir, base_dir) if self.workdir else ""
        d["extra_args"] = OrderedDict((s, self.extra_args.get(s, "")) for s in X.STEPS)
        d["steps"] = OrderedDict((s, bool(self.steps.get(s, True))) for s in X.STEPS)
        d["cfg"] = [[k, v] for k, v in self.cfg]
        return d

    @classmethod
    def from_json(cls, d, base_dir):
        d = _table(d, "extraction")
        ex = cls(workdir=os.path.abspath(base_dir))
        for f in fields(cls):
            if f.name not in ("workdir", "extra_args", "steps", "cfg"):
                setattr(ex, f.name, _text(d.get(f.name), "extraction." + f.name, getattr(ex, f.name)))
        wd = os.path.expanduser(_text(d.get("workdir"), "extraction.workdir", ""))
        ex.workdir = os.path.normpath(os.path.join(os.path.abspath(base_dir), wd))
        extra = _table(d.get("extra_args"), "extraction.extra_args")
        steps = _table(d.get("steps"), "extraction.steps")
        for key, table in (("extra_args", extra), ("steps", steps)):
            for name in table:
                if name not in X.STEPS:
                    raise SetupError("extraction.%s: unknown step %r (known: %s)" % (key, name, ", ".join(X.STEPS)))
        for s in X.STEPS:
            ex.extra_args[s] = _text(extra.get(s), "extraction.extra_args." + s, "")
            on = steps.get(s, True)
            if not isinstance(on, bool):
                raise SetupError("extraction.steps.%s must be true or false, got %r" % (s, on))
            ex.steps[s] = on
        if d.get("cfg") is not None:
            if not isinstance(d["cfg"], list):
                raise SetupError("extraction.cfg must be a list of [key, value] pairs")
            ex.cfg = []
            for n, pair in enumerate(d["cfg"], 1):
                if not isinstance(pair, list) or len(pair) != 2:
                    raise SetupError("extraction.cfg entry %d is not a [key, value] pair" % n)
                ex.cfg.append([_text(x, "extraction.cfg entry %d" % n, "") for x in pair])
        return ex


@dataclass
class Setup:
    extraction: Extraction = field(default_factory=Extraction)
    path: str = ""                                                # the setup file; '' = not saved yet
    extra: dict = field(default_factory=OrderedDict)              # unknown top-level keys, written back
    extraction_extra: dict = field(default_factory=OrderedDict)   # unknown keys of `extraction`, written back

    @classmethod
    def new(cls, path=None):
        """Default setup for a file that does not exist yet (nothing is written)."""
        path = os.path.abspath(str(path)) if path else default_setup_path()
        return cls(Extraction(workdir=os.path.dirname(path)), path)

    def dumps(self, base_dir):
        d = OrderedDict([("version", SCHEMA_VERSION), ("extraction", self.extraction.to_json(base_dir))])
        for target, extra in ((d["extraction"], self.extraction_extra), (d, self.extra)):
            for k, v in extra.items():
                target.setdefault(k, v)
        return json.dumps(d, indent=2) + "\n"

    def save(self, path=None):
        """Atomic save to path (default: the file it came from); returns the path."""
        path = path or self.path
        if not path:
            raise SetupError("no setup file name given")
        path = os.path.abspath(str(path))
        try:
            atomic_write_text(path, self.dumps(os.path.dirname(path)))
        except OSError as e:
            raise SetupError("cannot write setup %s: %s" % (path, e))
        self.path = path
        return path

    @classmethod
    def load(cls, path):
        path = os.path.abspath(str(path))
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh, object_pairs_hook=OrderedDict)
        except OSError as e:
            raise SetupError("cannot read setup %s: %s" % (path, e))
        except (ValueError, RecursionError) as e:                 # includes a wrong encoding
            raise SetupError("setup %s is not valid JSON: %s" % (path, e))
        try:
            if not isinstance(d, dict):
                raise SetupError("must be a JSON object, got %s" % type(d).__name__)
            ver = d.get("version", SCHEMA_VERSION)
            if isinstance(ver, bool) or not isinstance(ver, int) or not 1 <= ver <= SCHEMA_VERSION:
                raise SetupError("version %r is not supported (this tool reads up to %d)" % (ver, SCHEMA_VERSION))
            s = cls(Extraction.from_json(d.get("extraction"), os.path.dirname(path)), path)
        except SetupError as e:
            raise SetupError("setup %s: %s" % (path, e))
        s.extra = OrderedDict((k, v) for k, v in d.items() if k not in ("version", "extraction"))
        known = set(f.name for f in fields(Extraction))
        s.extraction_extra = OrderedDict((k, v) for k, v in (d.get("extraction") or {}).items() if k not in known)
        return s
