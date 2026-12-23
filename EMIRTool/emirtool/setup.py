"""
setup.py -- the setup data model and its JSON file (no Qt).

One JSON file, by default `emirtool.json` in the current directory. The top-level key `extraction` holds the design,
the folders and the CDL, GDS and LPE steps; `subckt`, `sig` and `vec` the other preprocessing steps; `run` the XA run.
A missing section or key gets its default. Keys this version does not know, at the top level and inside a section, are
kept and written back. The section of a removed step (REMOVED_STEP) is dropped, with a line in Setup.notes when the step
was selected; the former default of spf_file is replaced, with a line as well. Saving is atomic (temporary file and
rename).

Up to version 4 (0.13.0) the file held the table of a config file that the tool wrote, and a row of it was the switch.
Both are gone: the config file is the engineer's, extraction.target_pwra says whether the extraction gets it. The state
is carried over (_old_switch), with a line (TABLE_TEXT). The rows are not lost: the first save that replaces such a file
keeps its bytes beside it (COPY_SUFFIX, see _keep_old).

Folders: extraction.workdir is the work area, absolute in memory; in the file it is relative to the setup file when it
lies under its directory. extraction.verif_dir (the extraction commands), extraction.lib_dir (the libraries that are
listed) and run.rundir (the EMIR folder) are kept as typed and seen from the work area; {cell} and {lib} in run.rundir
are replaced where it is used (deck.rundir). A file of version 1 had one work directory for everything: see
Setup._upgrade.

Every value is text exactly as typed, because it goes to the command line as typed (`10e-15` stays `10e-15`).
"""
import itertools
import json
import os
from collections import OrderedDict
from dataclasses import dataclass, field, fields

from . import vcd2vec as V
from . import xa as XA
from . import xcalibre as X

__all__ = ["SCHEMA_VERSION", "SETUP_NAME", "SetupError", "REMOVED_STEP", "REMOVED_TEXT", "COPY_SUFFIX", "Extraction",
           "Subckt", "Sig", "Vec", "Run", "Setup", "default_setup_path", "atomic_write_text", "atomic_write_bytes"]

SCHEMA_VERSION = 5
COPY_SUFFIX = ".before-0.14.0"                                # copy of a setup file that held a config table
SETUP_NAME = "emirtool.json"
OLD_SPF_KEY = "lpe_output"                                    # name of extraction.spf_file in version 0.1.0
OLD_SPF_DEFAULT = "{cell}.pwr.spf"                            # its default, a guess, up to version 0.5.0
OLD_SPF_TEXT = "spf_file was the former default %s, a guess, and is now %s" % (OLD_SPF_DEFAULT, X.SPF_DEFAULT)
TABLE_TEXT = "the config table was removed in version 0.14.0: EMIRTool no longer writes the config file and expects " \
             "it at the top of the work area. The switch \"%s\" is %%s" % X.PWRA_LABEL
OLD_YES_TEXT = " (up to version 0.7.0 every extraction got the file; for the power SPF file %s)" % X.PWRA_ON
OLD_CFG_KEYS = ("cfg", "cfg_written_sha256", "target_pwra")    # up to version 4; the last one was never stored
REMOVED_STEP = "config"                                       # step and section of the versions 0.2.0 to 0.3.4
REMOVED_TEXT = "the step %s was removed in version 0.4.0: the verification folder is expected to exist" % REMOVED_STEP
_tmp_ids = itertools.count(1)


class SetupError(Exception):
    """The setup file cannot be read or written; the message names the file and the problem."""


# ======================================================================== helpers
def atomic_write_text(path, text, make_dir=True):
    """Write text (UTF-8, LF) to path: see atomic_write_bytes."""
    return atomic_write_bytes(path, text.encode("utf-8"), make_dir)


def atomic_write_bytes(path, data, make_dir=True):
    """Write data to path via a temporary file in the same directory and an atomic rename. A missing directory is made,
    unless make_dir is off: then it is an OSError.

    An existing file keeps its permission bits; a new one gets the usual ones (umask), so that a file
    written for a flow stays readable for the group as a hand-made one is."""
    path = os.path.abspath(str(path))
    d = os.path.dirname(path)
    if make_dir:
        os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.%d.%d.tmp" % (os.path.basename(path), os.getpid(), next(_tmp_ids)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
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
    workdir: str = field(default_factory=os.getcwd)       # the work area; absolute in memory
    verif_dir: str = "verification"                       # cdl, gds, lpe start here; seen from the work area
    lib_dir: str = "versic_libs"                          # libraries for the lists (libscan.py); '' = no scan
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
    cfg_file: str = X.field_default("cfg_file")           # the engineer's file; seen from the work area
    target_pwra: bool = False                             # the LPE step gets it, and writes the power SPF file
    spf_file: str = X.SPF_DEFAULT                         # result of the LPE with the config file: path or glob
    spf_plain_file: str = X.SPF_PLAIN_DEFAULT             # the same without it
    extra_args: dict = field(default_factory=_all_steps(""))      # step -> further arguments (shlex)
    steps: dict = field(default_factory=_all_steps(True))         # step -> selected

    def to_json(self, base_dir):
        d = OrderedDict()
        for f in fields(self):
            d[f.name] = getattr(self, f.name)
        d["workdir"] = _rel(self.workdir, base_dir) if self.workdir else ""
        d["extra_args"] = OrderedDict((s, self.extra_args.get(s, "")) for s in X.STEPS)
        d["steps"] = OrderedDict((s, bool(self.steps.get(s, True))) for s in X.STEPS)
        return d

    @classmethod
    def from_json(cls, d, base_dir):
        d = dict(_table(d, "extraction"))
        if d.get("spf_file") is None and d.get(OLD_SPF_KEY):  # 0.1.0; its empty default gives the new default
            d["spf_file"] = d[OLD_SPF_KEY]
        ex = cls(workdir=os.path.abspath(base_dir))
        for f in fields(cls):
            if f.name not in ("workdir", "extra_args", "steps", "target_pwra"):
                setattr(ex, f.name, _text(d.get(f.name), "extraction." + f.name, getattr(ex, f.name)))
        if d.get("target_pwra") is not None:
            ex.target_pwra = _bool(d["target_pwra"], "extraction.target_pwra")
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
        return ex


def _old_switch(d, version):
    """State of the switch in the extraction section of a file of version 4 or older. Up to version 2 it is off: every
    extraction got the config file, and the YES of its table was only the default. In version 3 the row X.OLD_CFG_KEY
    was the switch, in version 4 the row X.PWRA_KEY; a file without a table had the default, which was off."""
    table = _table(d, "extraction").get("cfg")
    if table is None:
        return False
    if not isinstance(table, list):
        raise SetupError("extraction.cfg must be a list of [key, value] pairs")
    pairs = []
    for n, pair in enumerate(table, 1):
        if not isinstance(pair, list) or len(pair) != 2:
            raise SetupError("extraction.cfg entry %d is not a [key, value] pair" % n)
        pairs.append(tuple(_text(x, "extraction.cfg entry %d" % n, "") for x in pair))
    return version > 2 and (X.OLD_CFG_KEY if version == 3 else X.PWRA_KEY, "YES") in pairs


def _keep_old(path):
    """Before a save replaces path: a setup file of version 4 or older that holds a config table is kept, byte for byte,
    as <name>COPY_SUFFIX. An existing copy stays. OSError when the copy cannot be made."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
            mode = os.fstat(fh.fileno()).st_mode & 0o777
    except FileNotFoundError:
        return
    try:
        d = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return                                                # no setup file
    ext = d.get("extraction") if isinstance(d, dict) else None
    if not isinstance(ext, dict) or not isinstance(ext.get("cfg"), list) or d.get("version", 1) not in (1, 2, 3, 4):
        return
    copy = path + COPY_SUFFIX
    try:
        fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    except FileExistsError:
        return
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        os.unlink(copy)                                       # half a copy would pass for the whole one next time
        raise


def _default(switches, name):
    return next(s.default for s in switches if s.field == name)


def _parameter(name):
    return next(d.default for d in V.parameters() if d.field == name)


@dataclass
class Subckt:
    """Instance file: the cell at the top level of the simulation."""
    selected: bool = False
    instance: str = "XI0"
    subckt_file: str = "I0.subckt"


@dataclass
class Sig:
    """Signal file of the vector conversion."""
    selected: bool = False
    get_pins: str = "get_pins.il"                         # SKILL script of the engineer
    sig_raw: str = "{cell}.pins.sig"                      # what the script writes
    sig_file: str = _default(V.SWITCHES, "sig_file")
    vih: str = _parameter("vih")
    vil: str = _parameter("vil")
    voh: str = _parameter("voh")
    vol: str = _parameter("vol")
    trise: str = _parameter("trise")
    tfall: str = _parameter("tfall")
    slope: str = _parameter("slope")
    scope: str = _parameter("scope")


@dataclass
class Vec:
    """Vector conversion."""
    selected: bool = False
    vcd2vec: str = V.DEFAULT_COMMAND
    vcd_file: str = _default(V.SWITCHES, "vcd_file")
    vec_file: str = _default(V.SWITCHES, "vec_file")
    extra_args: str = ""


def _block_folder():
    """The folder of the cell among the block folders of the work area."""
    from .blockfiles import FOLDER                        # here: core, which it needs, imports this module
    return FOLDER + "/{cell}"


@dataclass
class Run:
    """The XA run. Multi-line fields are texts with line breaks; relative paths are seen from the EMIR folder."""
    rundir: str = field(default_factory=_block_folder)    # the EMIR folder, {cell} and {lib}; seen from the work area
    xa: str = XA.DEFAULT_COMMAND
    format: str = XA.FORMAT.name
    mode: str = XA.MODES[0]
    deck_file: str = "{cell}_{mode}.sp"
    output: str = "{mode}/{cell}/{run}"                   # {run}: first unused run001, run002, ...
    xa_cfg: str = "xa.cfg"
    ratcl: str = "ra.ratcl"
    windows: list = field(default_factory=list, metadata={"row": (str, str)})       # [start, stop]
    header: str = XA.DEFAULT_HEADER
    temp: str = "125"
    tran_step: str = ""
    tran_stop: str = ""
    models: str = ""
    model_syntax: str = "spectre"                         # spectre | spice
    use_vec: bool = False
    vec_mode: str = "hsim"
    supplies: list = field(default_factory=lambda: [["VDD", "", True], ["VSS", "0", False]],
                           metadata={"row": (str, str, bool)})                      # [net, voltage, analysed]
    netlist: str = ""                                     # '' = the CDL file of the extraction
    probes: str = XA.DEFAULT_PROBES
    extra_lines: str = ""
    wave_text: bool = False                               # the deck asks for the text waveform file, for the tab Waves
    extra_args: str = ""
    env: str = ""                                         # NAME=VALUE lines
    done_text: str = ""                                   # text of the log that marks a complete run
    expect_initial: str = ""                              # result file patterns, one per line
    expect_emir: str = "*.rasim*"


SECTIONS = OrderedDict((("subckt", Subckt), ("sig", Sig), ("vec", Vec), ("run", Run)))


def _section_to_json(obj):
    return OrderedDict((f.name, getattr(obj, f.name)) for f in fields(obj))


def _bool(v, key):
    if not isinstance(v, bool):
        raise SetupError("%s must be true or false, got %r" % (key, v))
    return v


def _section_from_json(name, d):
    d, obj = _table(d, name), SECTIONS[name]()
    for f in fields(obj):
        key, value, old = "%s.%s" % (name, f.name), d.get(f.name), getattr(obj, f.name)
        if value is None:
            continue
        if isinstance(old, bool):
            value = _bool(value, key)
        elif isinstance(old, str):
            value = _text(value, key, old)
        else:
            shape = f.metadata["row"]
            if not isinstance(value, list) or any(not isinstance(r, list) or len(r) != len(shape) for r in value):
                raise SetupError("%s must be a list of rows with %d values" % (key, len(shape)))
            value = [[_bool(v, key) if t is bool else _text(v, key, "") for t, v in zip(shape, r)] for r in value]
        setattr(obj, f.name, value)
    return obj


@dataclass
class Setup:
    extraction: Extraction = field(default_factory=Extraction)
    path: str = ""                                                # the setup file; '' = not saved yet
    subckt: Subckt = field(default_factory=Subckt)
    sig: Sig = field(default_factory=Sig)
    vec: Vec = field(default_factory=Vec)
    run: Run = field(default_factory=Run)
    extra: dict = field(default_factory=OrderedDict)              # unknown top-level keys, written back
    section_extra: dict = field(default_factory=OrderedDict)      # section -> its unknown keys, written back
    notes: list = field(default_factory=list)                     # lines for the user from load(); not saved

    @classmethod
    def new(cls, path=None):
        """Default setup for a file that does not exist yet (nothing is written)."""
        path = os.path.abspath(str(path)) if path else default_setup_path()
        return cls(Extraction(workdir=os.path.dirname(path)), path)

    def apply(self, overrides):
        """Set fields: {'cell': ..., 'run.mode': ..., 'extra_args:cdl': ...}; a bare name is a field of
        `extraction`."""
        for key, value in (overrides or {}).items():
            if key.startswith("extra_args:"):
                self.extraction.extra_args[key.split(":")[1]] = value
                continue
            section, _, name = key.rpartition(".")
            obj = getattr(self, section or "extraction")
            if name not in (f.name for f in fields(obj)):
                raise SetupError("no setup field %s" % key)
            setattr(obj, name, value)

    def get(self, key):
        """Value of a field, named as in apply()."""
        if key.startswith("extra_args:"):
            return self.extraction.extra_args.get(key.split(":")[1], "")
        section, _, name = key.rpartition(".")
        return getattr(getattr(self, section or "extraction"), name)

    def _upgrade(self, d, base):
        """A file of version 1 had one work directory: every preprocessing command started there and every path was
        seen from there; the run directory was seen from the setup file, empty meant the work directory. The same
        files are used as before: both folders become the work directory unless the file says otherwise."""
        if (d.get("extraction") or {}).get("verif_dir") is None:
            self.extraction.verif_dir = "."
        if (d.get("run") or {}).get("rundir") is None:
            self.run.rundir = ""                                  # not the default of today
        work = self.extraction.workdir
        run = os.path.normpath(os.path.join(base, os.path.expanduser(self.run.rundir))) if self.run.rundir else work
        self.run.rundir = _rel(run, work)
        if run == work:
            return
        back = os.path.relpath(work, run)
        if os.path.isabs(self.run.rundir) or os.path.realpath(os.path.join(run, back)) != os.path.realpath(work):
            back = work
        for obj, name in ((self.subckt, "subckt_file"), (self.sig, "sig_raw"), (self.sig, "sig_file"),
                          (self.vec, "vcd_file"), (self.vec, "vec_file")):
            if getattr(obj, name):
                setattr(obj, name, os.path.join(back, getattr(obj, name)))

    def dumps(self, base_dir):
        d = OrderedDict([("version", SCHEMA_VERSION), ("extraction", self.extraction.to_json(base_dir))])
        for name in SECTIONS:
            d[name] = _section_to_json(getattr(self, name))
        for target, extra in [(d[n], x) for n, x in self.section_extra.items()] + [(d, self.extra)]:
            for k, v in extra.items():
                target.setdefault(k, v)
        return json.dumps(d, indent=2) + "\n"

    def save(self, path=None):
        """Atomic save to path (default: the file it came from); returns the path. The first save over a file with a
        config table keeps that file beside it (_keep_old); when it cannot, nothing is replaced."""
        path = path or self.path
        if not path:
            raise SetupError("no setup file name given")
        path = os.path.abspath(str(path))
        from .extract import no_new_folder                        # here: extract imports this module
        why = no_new_folder(self.extraction, os.path.dirname(path))
        if why:
            raise SetupError("cannot write setup %s: %s" % (path, why))
        try:
            _keep_old(path)
        except OSError as e:
            raise SetupError("cannot write setup %s: its former content cannot be kept as %s: %s" % (
                path, os.path.basename(path) + COPY_SUFFIX, e))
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
            ver = d.get("version", 1)
            if isinstance(ver, bool) or not isinstance(ver, int) or not 1 <= ver <= SCHEMA_VERSION:
                raise SetupError("version %r is not supported (this tool reads up to %d)" % (ver, SCHEMA_VERSION))
            removed = d.pop(REMOVED_STEP, None)
            base = os.path.dirname(path)
            if ver < 5:
                on, held = _old_switch(d.get("extraction"), ver), dict(d.get("extraction") or {}).get("cfg") is not None
                d["extraction"] = OrderedDict((k, v) for k, v in (d.get("extraction") or {}).items()
                                              if k not in OLD_CFG_KEYS)
            s = cls(Extraction.from_json(d.get("extraction"), base), path)
            if ver < 5:
                s.extraction.target_pwra = on
            for name in SECTIONS:
                setattr(s, name, _section_from_json(name, d.get(name)))
        except SetupError as e:
            raise SetupError("setup %s: %s" % (path, e))
        if isinstance(removed, dict) and removed.get("selected") is True:
            s.notes.append("setup %s: %s" % (path, REMOVED_TEXT))
        if s.extraction.spf_file == OLD_SPF_DEFAULT:
            s.extraction.spf_file = X.SPF_DEFAULT
            s.notes.append("setup %s: %s" % (path, OLD_SPF_TEXT))
        if ver < 5:
            text = TABLE_TEXT % ("on" if on else "off") + (OLD_YES_TEXT if ver < 3 else "")
            if held:
                copy = os.path.basename(path) + COPY_SUFFIX
                text += ". %s exists already: it stays, and no copy of this file is made" % copy if os.path.lexists(
                    path + COPY_SUFFIX) else ". The first save keeps this file with its table as %s" % copy
            s.notes.append("setup %s: %s" % (path, text))
        if ver == 1:
            s._upgrade(d, base)
        s.extra = OrderedDict((k, v) for k, v in d.items() if k not in ("version", "extraction") + tuple(SECTIONS))
        for name in ("extraction",) + tuple(SECTIONS):
            known = set(f.name for f in fields(getattr(s, name))) | ({OLD_SPF_KEY} if name == "extraction" else set())
            s.section_extra[name] = OrderedDict((k, v) for k, v in (d.get(name) or {}).items() if k not in known)
        return s
