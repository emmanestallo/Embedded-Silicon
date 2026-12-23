"""
setup.py -- the setup data model and its JSON file (no Qt).

One JSON file, by default `emirtool.json` in the current directory. The top-level key `extraction` holds the design,
the folders and the CDL, GDS and LPE steps; `subckt`, `sig` and `vec` the other preprocessing steps; `run` the XA run.
A missing section or key gets its default. Keys this version does not know, at the top level and inside a section, are
kept and written back. The section of a removed step (REMOVED_STEP) is dropped, with a line in Setup.notes when the step
was selected; the former default of spf_file is replaced, with a line as well. The switch of the config file is a
row of its table (Extraction.target_pwra). A file of version 1 or 2 is loaded with the switch off, with a line
(OLD_YES_TEXT): up to 0.7.0 every extraction got the config file, and YES was only the default. In a file of version 3
(0.8.0) another row was the switch: its state is carried over, with a line (OLD_SWITCH_TEXT). Saving is atomic
(temporary file and rename).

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

__all__ = ["SCHEMA_VERSION", "SETUP_NAME", "SetupError", "REMOVED_STEP", "REMOVED_TEXT", "Extraction", "Subckt", "Sig",
           "Vec", "Run", "Setup", "default_setup_path", "atomic_write_text", "atomic_write_bytes"]

SCHEMA_VERSION = 4
SETUP_NAME = "emirtool.json"
OLD_SPF_KEY = "lpe_output"                                    # name of extraction.spf_file in version 0.1.0
OLD_SPF_DEFAULT = "{cell}.pwr.spf"                            # its default, a guess, up to version 0.5.0
OLD_SPF_TEXT = "spf_file was the former default %s, a guess, and is now %s" % (OLD_SPF_DEFAULT, X.SPF_DEFAULT)
OLD_YES_TEXT = "the config file is passed only with %s: YES, which was only the default until now: it is off after " \
               "this update. To get the power SPF file, %%s" % X.PWRA_KEY
OLD_SWITCH_TEXT = "the switch of the config file is now the row %s, no longer %s. Its state is carried over: %%s" % (
    X.PWRA_KEY, X.OLD_CFG_KEY)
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
    cfg_file: str = X.field_default("cfg_file")
    spf_file: str = X.SPF_DEFAULT                         # result of the LPE with the config file: path or glob
    spf_plain_file: str = X.SPF_PLAIN_DEFAULT             # the same without it
    extra_args: dict = field(default_factory=_all_steps(""))      # step -> further arguments (shlex)
    steps: dict = field(default_factory=_all_steps(True))         # step -> selected
    cfg: list = field(default_factory=X.cfg_defaults)             # [[key, value], ...] in file order
    cfg_written_sha256: str = ""                          # of the last cfg text this tool wrote

    @property
    def target_pwra(self):
        """The LPE step gets the config file: exactly when its table holds the key with YES. Nothing else is stored."""
        return any(k == X.PWRA_KEY and v == "YES" for k, v in self.cfg)

    @target_pwra.setter
    def target_pwra(self, on):
        """Set the row of the key (command line, older setup files); a missing row is added when it has to be YES."""
        rows = [pair for pair in self.cfg if pair[0] == X.PWRA_KEY]
        for pair in rows:
            pair[1] = "YES" if on else "NO"
        if on and not rows:
            self.cfg.append([X.PWRA_KEY, "YES"])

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
        d = dict(_table(d, "extraction"))
        if d.get("spf_file") is None and d.get(OLD_SPF_KEY):  # 0.1.0; its empty default gives the new default
            d["spf_file"] = d[OLD_SPF_KEY]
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
        `extraction`, or its property target_pwra (a bool)."""
        for key, value in (overrides or {}).items():
            if key.startswith("extra_args:"):
                self.extraction.extra_args[key.split(":")[1]] = value
                continue
            section, _, name = key.rpartition(".")
            obj = getattr(self, section or "extraction")
            if name not in (f.name for f in fields(obj)) and not isinstance(getattr(type(obj), name, None), property):
                raise SetupError("no setup field %s" % key)
            setattr(obj, name, value)

    def get(self, key):
        """Value of a field, named as in apply()."""
        if key.startswith("extra_args:"):
            return self.extraction.extra_args.get(key.split(":")[1], "")
        section, _, name = key.rpartition(".")
        return getattr(getattr(self, section or "extraction"), name)

    def _carry_switch(self, has_table):
        """A file of version 3: X.OLD_CFG_KEY was the switch. X.PWRA_KEY takes its state, and the old row becomes YES,
        because its NO was only the switch. A file without a table had the default, which was off."""
        old = [pair for pair in self.extraction.cfg if pair[0] == X.OLD_CFG_KEY]
        on = has_table and any(pair[1] == "YES" for pair in old)
        for pair in old:
            pair[1] = "YES"
        self.extraction.target_pwra = on
        return on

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
        """Atomic save to path (default: the file it came from); returns the path."""
        path = path or self.path
        if not path:
            raise SetupError("no setup file name given")
        path = os.path.abspath(str(path))
        from .extract import no_new_folder                        # here: extract imports this module
        why = no_new_folder(self.extraction, os.path.dirname(path))
        if why:
            raise SetupError("cannot write setup %s: %s" % (path, why))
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
            s = cls(Extraction.from_json(d.get("extraction"), base), path)
            for name in SECTIONS:
                setattr(s, name, _section_from_json(name, d.get(name)))
        except SetupError as e:
            raise SetupError("setup %s: %s" % (path, e))
        if isinstance(removed, dict) and removed.get("selected") is True:
            s.notes.append("setup %s: %s" % (path, REMOVED_TEXT))
        if s.extraction.spf_file == OLD_SPF_DEFAULT:
            s.extraction.spf_file = X.SPF_DEFAULT
            s.notes.append("setup %s: %s" % (path, OLD_SPF_TEXT))
        if ver < 3:
            s.extraction.target_pwra = False
            s.notes.append("setup %s: %s" % (path, OLD_YES_TEXT % X.pwra_on_text(s.extraction.cfg)))
        elif ver == 3:
            on = s._carry_switch((d.get("extraction") or {}).get("cfg") is not None)
            s.notes.append("setup %s: %s" % (path, OLD_SWITCH_TEXT % (
                "YES, the config file is passed" if on else "NO, the config file is not passed")))
        if ver == 1:
            s._upgrade(d, base)
        s.extra = OrderedDict((k, v) for k, v in d.items() if k not in ("version", "extraction") + tuple(SECTIONS))
        for name in ("extraction",) + tuple(SECTIONS):
            known = set(f.name for f in fields(getattr(s, name))) | ({OLD_SPF_KEY} if name == "extraction" else set())
            s.section_extra[name] = OrderedDict((k, v) for k, v in (d.get(name) or {}).items() if k not in known)
        return s
