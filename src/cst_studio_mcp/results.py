"""Reads CST results as numbers."""
import math
from typing import Any

from .session import CSTError, Session, invoke, invoke_bool

CURRENT_RUN = "3D:RunID:0"


def children(session: Session, path: str) -> list[str]:
    tree, found = session.tree, []
    item = invoke(tree, "GetFirstChildName", path)
    while item:
        found.append(item)
        item = invoke(tree, "GetNextItemName", item)
    return found


def tree(session: Session, path: str, depth: int, limit: int = 500) -> dict[str, Any]:
    if not invoke_bool(session.tree, "DoesTreeItemExist", path):
        raise CSTError(f"There is no tree item {path!r}. '1D Results' and 'Farfields' appear after a solver run.")
    items: list[str] = []

    def walk(parent: str, level: int) -> None:
        for child in children(session, parent):
            if len(items) >= limit:
                return
            items.append(child)
            if level > 1:
                walk(child, level - 1)

    walk(path, depth)
    return dict(items=items, truncated=len(items) >= limit)


def curve(session: Session, item: str, run: str = "") -> dict[str, Any]:
    """A 1D result: x, and y or complex (yre, yim)."""
    results = session.tree
    if not invoke_bool(results, "DoesTreeItemExist", item):
        raise CSTError(f"There is no result {item!r}. Use cst_result_tree to list them.")
    runs = list(invoke(results, "GetResultIDsFromTreeItem", item) or [])
    if not runs:
        raise CSTError(f"{item!r} has no results. It may be a folder: use cst_result_tree.")
    if run and run not in runs:
        raise CSTError(f"{item!r} has no run {run!r}. Available: {', '.join(runs)}")
    run = run or (CURRENT_RUN if CURRENT_RUN in runs else runs[-1])
    data = invoke(results, "GetResultFromTreeItem", item, run)
    kind = invoke(data, "GetResultObjectType")
    if kind not in ("1D", "1DC"):
        raise CSTError(f"{item!r} is a {kind} result, not a curve.")
    values = dict(item=item, run=run, runs=runs, x_label=invoke(data, "GetXLabel"),
                  y_label=invoke(data, "GetYLabel"), x=list(invoke(data, "GetArray", "x")))
    for name in ("yre", "yim") if kind == "1DC" else ("y",):
        values[name] = list(invoke(data, "GetArray", name))
    return values


def thin(values: dict[str, Any], max_points: int) -> dict[str, Any]:
    """Keep evenly spaced points, always with both ends."""
    count = len(values["x"])
    if count <= max_points:
        return values
    keep = [round(i * (count - 1) / (max_points - 1)) for i in range(max_points)]
    return {key: [value[i] for i in keep] if key in ("x", "y", "yre", "yim", "db") else value
            for key, value in values.items()} | dict(total_points=count)


def decibels(values: dict[str, Any]) -> list[float]:
    if "yre" not in values:
        raise CSTError(f"{values['item']!r} is not complex, so it is not an S-parameter. Use cst_result_1d.")
    return [20 * math.log10(max(math.hypot(re, im), 1e-15)) for re, im in zip(values["yre"], values["yim"])]


def bands(x: list[float], db: list[float], threshold: float) -> list[dict[str, float]]:
    """Ranges where the curve is at or below the threshold, with interpolated edges."""
    def edge(i: int) -> float:
        return x[i] + (threshold - db[i]) * (x[i + 1] - x[i]) / (db[i + 1] - db[i])

    found, start = [], x[0] if db and db[0] <= threshold else None
    for i in range(len(x) - 1):
        if db[i] > threshold >= db[i + 1]:
            start = edge(i)
        elif db[i] <= threshold < db[i + 1]:
            found.append((start, edge(i)))
            start = None
    if start is not None:
        found.append((start, x[-1]))
    return [dict(start=a, stop=b, width=b - a) for a, b in found]


def s_parameter(session: Session, item: str, threshold: float, run: str = "") -> dict[str, Any]:
    values = curve(session, item, run)
    if not values["x"]:
        raise CSTError(f"{item!r} has no points.")
    db = decibels(values)
    lowest = min(range(len(db)), key=db.__getitem__)
    return values | dict(db=db, minimum=dict(x=values["x"][lowest], db=db[lowest]),
                         threshold_db=threshold, bands_below_threshold=bands(values["x"], db, threshold))
