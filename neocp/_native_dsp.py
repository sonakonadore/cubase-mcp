"""Load the optional Rust audio kernels from this Python environment."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import os
from pathlib import Path
import sys

import numpy as np


@lru_cache(maxsize=1)
def _load() -> ctypes.CDLL | None:
    filename = {
        "darwin": "libcubase_dsp.dylib",
        "win32": "cubase_dsp.dll",
    }.get(sys.platform, "libcubase_dsp.so")
    path = Path(sys.prefix) / "libexec" / filename
    if not path.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(path))
        lib.cubase_dsp_version.argtypes = []
        lib.cubase_dsp_version.restype = ctypes.c_uint32
        if lib.cubase_dsp_version() != 1:
            return None
        lib.cubase_true_peak.argtypes = [
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p,
        ]
        lib.cubase_true_peak.restype = ctypes.c_double
    except (OSError, AttributeError):
        return None
    return lib


def true_peak(samples: np.ndarray, kernels: np.ndarray) -> float | None:
    if os.environ.get("CUBASE_MCP_DISABLE_RUST") == "1":
        return None
    if not samples.flags.c_contiguous or not samples.flags.aligned:
        return None
    lib = _load()
    if lib is None:
        return None
    return lib.cubase_true_peak(samples.ctypes.data, *samples.shape, kernels.ctypes.data)
