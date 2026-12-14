"""Result data model and readers (no GUI imports)."""
from .dataset import WaveError, Waveform, ResultTable, Dataset, canonical_name, display_name
from .touchstone import read_touchstone, write_touchstone
from .postfile import is_index_column

__all__ = ["WaveError", "Waveform", "ResultTable", "Dataset", "canonical_name", "display_name", "read_touchstone",
           "write_touchstone", "is_index_column"]
