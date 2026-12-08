import numpy as np
import pandas as pd
import pytest

from graphsuite.data_functions import ColumnFunction, apply_functions, compute, default_name


@pytest.fixture
def reps():
    return pd.DataFrame({"Time": [0, 1], "S1": [1.0, 2.0], "S2": [3.0, np.nan], "S3": [5.0, 6.0]})


def test_row_wise_functions(reps):
    cols = ["S1", "S2", "S3"]
    assert compute(reps, ColumnFunction("m", "Average", cols)).tolist() == [3.0, 4.0]
    sd = compute(reps, ColumnFunction("s", "Standard deviation", cols))
    assert sd[0] == pytest.approx(2.0) and sd[1] == pytest.approx(np.std([2, 6], ddof=1))
    sem = compute(reps, ColumnFunction("e", "Standard error (SEM)", cols))
    assert sem[0] == pytest.approx(2.0 / np.sqrt(3))
    assert compute(reps, ColumnFunction("c", "Count", cols)).tolist() == [3, 2]
    assert compute(reps, ColumnFunction("x", "Max", cols)).tolist() == [5, 6]
    assert compute(reps, ColumnFunction("n", "Min", ["S1", "gone"])).tolist() == [1, 2]


def test_functions_chain_and_names(reps):
    funcs = [ColumnFunction("Mean", "Average", ["S1", "S3"]),
             ColumnFunction("Double", "Sum", ["Mean", "S1"])]
    apply_functions(reps, funcs)
    assert reps["Double"].tolist() == [4.0, 6.0]
    assert default_name("Average", ["S1", "S3"], []) == "Mean"
    assert default_name("Average", ["S1", "S3"], ["Mean"]) == "Mean (S1-S3)"
    assert default_name("Standard deviation", ["S1"], []) == "Stdev"
