"""Trusted full-array NetCDF checks for NEMO history and restart output."""
from __future__ import annotations

import math
from pathlib import Path
import stat

from netCDF4 import Dataset
import numpy as np

MAX_FILE = 256 * 1024**2
VOLATILE_GLOBAL_ATTRIBUTES = {"TimeStamp", "file_name"}


def _regular(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FILE:
        raise ValueError("output_file_shape")


def _value(value):
    array = np.asarray(value)
    if array.dtype.kind in "SU":
        return array.astype("U").tolist()
    if array.ndim == 0:
        return array.item()
    return array.tolist()


def read_netcdf(path: Path) -> dict:
    _regular(path)
    arrays = {}
    schemas = {}
    with Dataset(path, "r") as data:
        data.set_auto_maskandscale(False)
        dimensions = {name: (len(value), value.isunlimited()) for name, value in data.dimensions.items()}
        attributes = {
            name: _value(data.getncattr(name))
            for name in data.ncattrs()
            if name not in VOLATILE_GLOBAL_ATTRIBUTES
        }
        for name, variable in data.variables.items():
            array = np.asarray(variable[:])
            if array.nbytes > MAX_FILE:
                raise ValueError("output_array_size")
            if array.dtype.kind in "fiu" and array.size and not np.all(np.isfinite(array)):
                raise ValueError("nonfinite_output:" + name)
            if array.dtype.kind not in "fiuSU":
                raise ValueError("unsupported_output_dtype:" + name)
            arrays[name] = array.copy()
            schemas[name] = {
                "dimensions": list(variable.dimensions),
                "shape": list(array.shape),
                "dtype": str(array.dtype),
                "attributes": {key: _value(variable.getncattr(key)) for key in variable.ncattrs()},
            }
    if not arrays:
        raise ValueError("empty_output_netcdf")
    return {"arrays": arrays, "schemas": schemas, "dimensions": dimensions, "attributes": attributes}


def equivalent(actual: dict, expected: dict, *, exact: bool = False) -> None:
    for key in ("schemas", "dimensions", "attributes"):
        if actual[key] != expected[key]:
            raise ValueError("output_schema_mismatch:" + key)
    if actual["arrays"].keys() != expected["arrays"].keys():
        raise ValueError("output_schema_mismatch:variables")
    for name, array in actual["arrays"].items():
        other = expected["arrays"][name]
        # A restarted NEMO run recomputes the scalar elapsed-day accumulator
        # and can differ by one binary64 ulp although every prognostic array
        # and integer step/calendar field is bit-identical.
        if exact and name == "adatrj":
            ok = np.allclose(array, other, rtol=1e-14, atol=0)
        elif exact or array.dtype.kind in "iuSU":
            ok = np.array_equal(array, other)
        else:
            ok = np.allclose(array, other, rtol=2e-7, atol=2e-9)
        if not ok:
            raise ValueError("full_array_mismatch:" + name)


def _ranked(directory: Path, pattern: str) -> list[Path]:
    paths = sorted(directory.glob(pattern))
    if len(paths) != 2:
        raise ValueError("rank_output_coverage")
    return paths


def _coverage(outputs: list[dict]) -> dict:
    ranges = []
    global_size = None
    for output in outputs:
        attrs = output["attributes"]
        if int(attrs.get("DOMAIN_number_total", -1)) != 2:
            raise ValueError("domain_partition_count")
        size = tuple(int(x) for x in attrs["DOMAIN_size_global"])
        first = tuple(int(x) for x in attrs["DOMAIN_position_first"])
        last = tuple(int(x) for x in attrs["DOMAIN_position_last"])
        if global_size is None:
            global_size = size
        elif size != global_size:
            raise ValueError("domain_partition_shape")
        if first[1] != 1 or last[1] != size[1]:
            raise ValueError("domain_partition_y_coverage")
        ranges.append((first[0], last[0]))
    ranges.sort()
    if global_size is None or ranges[0][0] != 1 or ranges[-1][1] != global_size[0] or ranges[0][1] + 1 != ranges[1][0]:
        raise ValueError("domain_partition_x_coverage")
    return {"global_size": list(global_size), "x_ranges": [list(x) for x in ranges]}


def read_run(directory: Path, recipe: dict) -> dict:
    experiment = "IA_" + recipe["variant"]
    split = recipe["checkpoint"]
    final = recipe["steps"]
    split_files = _ranked(directory, f"{experiment}_{split:08d}_restart_*.nc")
    final_files = _ranked(directory, f"{experiment}_{final:08d}_restart_*.nc")
    history_files = _ranked(directory, f"{experiment}_{split}s_*_*.nc")
    split_outputs = [read_netcdf(path) for path in split_files]
    final_outputs = [read_netcdf(path) for path in final_files]
    history_outputs = [read_netcdf(path) for path in history_files]
    coverage = _coverage(final_outputs)
    return {
        "split_files": split_files,
        "final_files": final_files,
        "split": split_outputs,
        "final": final_outputs,
        "history": history_outputs,
        "coverage": coverage,
    }


def compare_runs(actual: dict, expected: dict, *, exact: bool = False) -> None:
    if actual["coverage"] != expected["coverage"]:
        raise ValueError("domain_coverage_mismatch")
    for section in ("split", "final", "history"):
        if len(actual[section]) != len(expected[section]):
            raise ValueError("rank_output_coverage")
        for left, right in zip(actual[section], expected[section], strict=True):
            equivalent(left, right, exact=exact)


def compare_final(actual_directory: Path, expected: dict, recipe: dict) -> None:
    experiment = "IA_" + recipe["variant"]
    paths = _ranked(actual_directory, f"{experiment}_{recipe['steps']:08d}_restart_*.nc")
    outputs = [read_netcdf(path) for path in paths]
    if _coverage(outputs) != expected["coverage"]:
        raise ValueError("restart_domain_coverage_mismatch")
    for left, right in zip(outputs, expected["final"], strict=True):
        equivalent(left, right, exact=True)


def science(run: dict) -> dict:
    required_restart = {"sshn", "un", "vn", "tn", "sn", "kt", "rdt"}
    required_history = {"vovecrtz", "votkeavt", "votkeavm", "time_counter"}
    if any(not required_restart.issubset(item["arrays"]) for item in run["final"]):
        raise ValueError("restart_science_fields_missing")
    if any(not required_history.issubset(item["arrays"]) for item in run["history"]):
        raise ValueError("history_science_fields_missing")
    before = np.concatenate([item["arrays"]["tn"].reshape(-1) for item in run["split"]])
    after = np.concatenate([item["arrays"]["tn"].reshape(-1) for item in run["final"]])
    if before.shape != after.shape or not np.any(np.abs(after - before) > 1e-10):
        raise ValueError("ocean_state_not_evolved")
    heat_drift = abs(float(after.sum()) - float(before.sum())) / max(1.0, abs(float(before.sum())))
    ssh_before = sum(float(item["arrays"]["sshn"].sum()) for item in run["split"])
    ssh_after = sum(float(item["arrays"]["sshn"].sum()) for item in run["final"])
    ssh_drift = abs(ssh_after - ssh_before) / max(1.0, abs(ssh_before))
    velocity_max = max(
        float(np.max(np.abs(item["arrays"][name])))
        for item in run["final"]
        for name in ("un", "vn")
    )
    # LOCK_EXCHANGE uses an explicit free surface and domain decomposition;
    # the unweighted T-grid inventory moves by a few parts per million even
    # in the pristine run.  This is a bounded physical sanity check, while
    # correctness itself is enforced by complete pristine-array comparison.
    if not math.isfinite(heat_drift) or heat_drift > 1e-5:
        raise ValueError("heat_inventory_drift")
    if not math.isfinite(ssh_drift) or ssh_drift > 2e-8:
        raise ValueError("volume_inventory_drift")
    if not math.isfinite(velocity_max) or velocity_max <= 1e-10:
        raise ValueError("ocean_velocity_not_evolved")
    return {
        "global_domain_coverage": run["coverage"],
        "heat_inventory_relative_drift": heat_drift,
        "volume_inventory_relative_drift": ssh_drift,
        "maximum_velocity": velocity_max,
        "full_restart_fields_checked": len(run["final"][0]["arrays"]),
        "direct_history_fields_checked": len(run["history"][0]["arrays"]),
    }
