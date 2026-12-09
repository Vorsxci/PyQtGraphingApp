"""Write small synthetic Andor .sif files for the tests.

The layout follows what :mod:`graphsuite.sif_reader` (and sif_parser) read
for SIF version 65567. It is not a byte-exact Andor file, so a real file is
still the final check.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np


def write_sif(path: Path, data: np.ndarray, calibration=(500.0, 0.1, 0.0, 0.0),
              excitation: float = 532.0, version: int = 65567) -> Path:
    """``data`` is frames x height x width."""
    data = np.asarray(data, dtype="<f4")
    n, h, w = data.shape
    out = bytearray()
    a = out.extend
    a(b"Andor Technology Multi-Channel File\n")
    a(b"65538 1\n")
    a(f"{version} 0 0 1 1540956289 -70.0 ".encode())
    a(b"0000000000")  # 10 blank bytes
    a(b"0 0.5 0.5 0.5 1 \x00 0.0 1e-06 0 1 0.0 0 0 0.0 ")
    a(b"0 " * 16)
    a(b"500.0 rest of line\n")
    a(b"DU420_BEX2_DD\n")
    a(b"1024 256\n")
    a(b"8\norig.sif \n")
    a(b"65538 0\n\n")
    a(b"65538 \x01\x00\x00\x00\x00\x00\x00 0.0 0.0\n")
    if version > 65565:
        a(b"line\n" * 8)
        a(b"0 SR-303i\n")
        a(b"intensifier\n")
        a(b"0 0 0 0 0 0 0 0\n")
        a(b"line\n" * 8)
    elif version in (65559, 65564):
        a(b"line\n" * 8)
        a(b"0 SR-303i\n")
    cal = " ".join(repr(float(c)) for c in calibration)
    a(f"65539 {cal}\n".encode())
    a(b"0 1 0 0\n")
    a(b"0 1 0 0\n")
    a(f"{excitation}\n".encode())
    a(b"422\n13\n13\n")
    a(b"12\nPixel number6\nCounts12\nPixel number")
    a(f"65541 1 {h} {w} 1 {n} 1 {n * w * h} {w * h}\n".encode())
    a(f"65538 1 {h} {w} 1 1 1 0 0\n".encode())
    for _ in range(n):
        a(b"0\n")
    a(b"0\n")
    a(data.tobytes())
    Path(path).write_bytes(bytes(out))
    return Path(path)
