"""
registry.py -- the function registry of the calculator (the GUI's ƒx menu reads FUNCTIONS).

FUNCTIONS: ordered dict name -> FunctionInfo(name, group, signature, doc, fn, alias_of, wants_src).
Aliases (db, phase, re, im, avg, gm, sndr) are entries of their own with alias_of set to the
primary name; a menu lists the entries whose alias_of is None. Lookups are by lower-case name.
"""
import collections
import inspect

__all__ = ["FunctionInfo", "FUNCTIONS", "GROUPS", "register", "sort_registry"]

GROUPS = ("Math", "Complex / AC", "Waveform", "Time-domain measure", "AC measure", "Spectrum", "Noise", "X-Y")

FunctionInfo = collections.namedtuple("FunctionInfo", "name group signature doc fn alias_of wants_src")
FunctionInfo.__new__.__defaults__ = (None, False)

FUNCTIONS = collections.OrderedDict()
_SIGNATURES = {}


def register(name, group, signature, doc, aliases=(), wants_src=False):
    """Decorator: register fn under `name` (and `aliases`) in `group`.

    signature: the text shown to the user, e.g. 'cross(w, level, n=1, dir="either")'.
    wants_src: fn receives a keyword `srcs` with the source text of each argument (yvsy names its axes).
    """
    if group not in GROUPS:
        raise ValueError("unknown function group %r" % group)

    def deco(fn):
        info = FunctionInfo(name, group, signature, doc, fn, None, wants_src)
        FUNCTIONS[name] = info
        _SIGNATURES[name] = inspect.signature(fn)
        for a in aliases:
            FUNCTIONS[a] = FunctionInfo(a, group, signature.replace(name + "(", a + "(", 1),
                                        "Alias of %s. %s" % (name, doc), fn, name, wants_src)
            _SIGNATURES[a] = _SIGNATURES[name]
        return fn
    return deco


def py_signature(name):
    return _SIGNATURES[name]


def sort_registry():
    """Order FUNCTIONS by group (GROUPS order), keeping registration order inside a group."""
    items = list(FUNCTIONS.items())
    items.sort(key=lambda kv: GROUPS.index(kv[1].group))      # stable
    FUNCTIONS.clear()
    FUNCTIONS.update(items)
