import os
from pathlib import Path

import matplotlib
import pandas as pd
import pytest

matplotlib.use("Agg")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def wide_df() -> pd.DataFrame:
    return pd.DataFrame({
        "month": ["Jan", "Feb", "Mar", "Apr"],
        "north": [10.0, 12.0, 15.0, 11.0],
        "south": [5.0, 6.0, 4.0, 7.0],
    })


@pytest.fixture
def long_df() -> pd.DataFrame:
    return pd.DataFrame({
        "t": [0, 0, 0, 0, 1, 1, 1, 1],
        "cond": ["a", "a", "b", "b", "a", "a", "b", "b"],
        "v": [1.0, 3.0, 10.0, 12.0, 2.0, 4.0, 20.0, 22.0],
    })
