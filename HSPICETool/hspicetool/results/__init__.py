"""Result data model and readers (no GUI imports)."""
from .dataset import WaveError, Waveform, ResultTable, Dataset, canonical_name
from .touchstone import read_touchstone, write_touchstone

__all__ = ["WaveError", "Waveform", "ResultTable", "Dataset", "canonical_name", "read_touchstone", "write_touchstone"]
