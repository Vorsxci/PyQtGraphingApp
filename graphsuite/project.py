"""Project files (``.pgs``): a whole session saved as one zip (no Qt here).

Layout of the zip::

    project.json        format version, datasets, graphs, which graph is open
    data/0.csv, ...     each dataset's table as it is in the app

Data is stored inside the project rather than pointing at the original CSVs,
so edits made in the app are kept and the original files are never written.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

FORMAT_VERSION = 1
EXTENSION = ".pgs"


@dataclass
class GraphDoc:
    """One graph sub-tab: its chart spec plus its own undo history."""

    name: str
    spec: dict  # ChartSpec.to_dict()
    undo: list = field(default_factory=list)
    redo: list = field(default_factory=list)
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)  # figures refer to graphs by this


@dataclass
class DatasetRecord:
    key: str
    source: str  # original CSV path ("" if unknown)
    df: pd.DataFrame
    functions: list[dict] = field(default_factory=list)  # ColumnFunction.to_dict()
    region: dict | None = None  # table_finder.TableRegion.to_dict() for instrument files
    part: str | None = None  # which table of a multi-table source (.sif: "spectra", "image:0")


@dataclass
class Project:
    datasets: list[DatasetRecord] = field(default_factory=list)
    graphs: list[GraphDoc] = field(default_factory=list)
    active_graph: int = 0
    figure: dict = field(default_factory=dict)  # FigureTab.to_dict()


def save_project(path: str | Path, project: Project) -> Path:
    path = Path(path)
    if path.suffix.lower() != EXTENSION:
        path = path.with_suffix(EXTENSION)
    meta = {
        "format": "PubliGraph Studio project",
        "version": FORMAT_VERSION,
        "datasets": [{"key": d.key, "source": d.source, "file": f"data/{i}.csv",
                      "functions": d.functions, "region": d.region, "part": d.part}
                     for i, d in enumerate(project.datasets)],
        "graphs": [{"name": g.name, "uid": g.uid, "spec": g.spec} for g in project.graphs],
        "active_graph": project.active_graph,
        "figure": project.figure,
    }
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps(meta, indent=2))
        for i, d in enumerate(project.datasets):
            zf.writestr(f"data/{i}.csv", d.df.to_csv(index=False))
    tmp.replace(path)  # never leave a half-written project behind
    return path


def load_project(path: str | Path) -> Project:
    path = Path(path)
    with zipfile.ZipFile(path) as zf:
        meta = json.loads(zf.read("project.json"))
        if meta.get("version", 0) > FORMAT_VERSION:
            raise ValueError("This project was saved by a newer version of PubliGraph Studio.")
        datasets = []
        for d in meta.get("datasets", []):
            df = pd.read_csv(io.BytesIO(zf.read(d["file"])))
            datasets.append(DatasetRecord(key=d["key"], source=d.get("source", ""), df=df,
                                          functions=list(d.get("functions", [])),
                                          region=d.get("region"), part=d.get("part")))
    graphs = [GraphDoc(name=g["name"], spec=g["spec"], uid=g.get("uid") or uuid.uuid4().hex)
              for g in meta.get("graphs", [])]
    active = int(meta.get("active_graph", 0))
    return Project(datasets, graphs, min(max(active, 0), max(len(graphs) - 1, 0)),
                   dict(meta.get("figure") or {}))
