"""
wavemath -- the waveform calculator: expressions over simulation results, pure numpy (no Qt).

    from hspicetool.wavemath import evaluate, table_resolver, FUNCTIONS
    r = evaluate("db20(v(out)/v(in))", table_resolver(table))      # Waveform
    m = evaluate("risetime(v(out))", table_resolver(table))        # float (a Measure with .unit)

FUNCTIONS lists every function by group for the GUI's function menu (entries with alias_of set are
aliases). Every error is a WaveError whose message names the signal or function and what to change.
"""
from ..results.dataset import WaveError, Waveform
from .registry import FUNCTIONS, FunctionInfo, GROUPS, sort_registry
from . import basic, measures, spectrum, noise          # noqa: F401  (register the functions)
from .core import Measure
from .parser import evaluate, parse, describe, table_resolver, TableResolver, CONSTANTS
from .spectrum import window

sort_registry()

__all__ = ["evaluate", "parse", "describe", "table_resolver", "TableResolver", "FUNCTIONS", "FunctionInfo", "GROUPS",
           "CONSTANTS", "WaveError", "Waveform", "Measure", "window"]
