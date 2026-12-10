"""Trusted, bounded readers for complete ICON NetCDF histories and restarts."""
from __future__ import annotations

import math
from pathlib import Path
import stat

import netCDF4
import numpy as np

MAX_FILE = 160 * 1024**2
MAX_FILES = 80
MAX_VALUES = 180_000_000
RTOL = 5e-10
ATOL = 5e-12


def _regular_netcdf(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FILE:
        raise ValueError("native_output_regular_bounded_file_required")
    with path.open("rb") as stream:
        if stream.read(4) not in (b"CDF\x01", b"CDF\x02", b"CDF\x05"):
            raise ValueError("native_classic_netcdf_required")


def _selectors(variable):
    if variable.ndim == 0:
        yield Ellipsis
        return
    trailing = math.prod(variable.shape[1:]) or 1
    step = max(1, 1_000_000 // trailing)
    for start in range(0, variable.shape[0], step):
        yield slice(start, min(variable.shape[0], start + step))


def _chunks(variable):
    for selector in _selectors(variable):
        yield np.asarray(variable[selector])


def _inspect(path: Path) -> dict:
    _regular_netcdf(path)
    values = 0
    variables = []
    with netCDF4.Dataset(path) as dataset:
        dataset.set_auto_mask(False)
        for name, variable in dataset.variables.items():
            if variable.dtype.kind not in "iuf" or variable.size <= 0:
                raise ValueError("native_variable_type_or_size:" + name)
            values += int(variable.size)
            if values > MAX_VALUES:
                raise ValueError("native_output_value_limit")
            for chunk in _chunks(variable):
                if not np.isfinite(chunk).all():
                    raise ValueError("native_nonfinite_value:" + name)
            variables.append(
                {
                    "name": name,
                    "dtype": str(variable.dtype),
                    "shape": list(variable.shape),
                    "values": int(variable.size),
                }
            )
        times = [float(value) for value in np.asarray(dataset["time"][:]).reshape(-1)]
    return {
        "file": path.name,
        "bytes": path.stat().st_size,
        "values": values,
        "variables": variables,
        "times": times,
    }


def read_run(root: Path, family: str, stop_seconds: int, output_seconds: int) -> dict:
    if family not in {"hadley", "jabw"}:
        raise ValueError("native_family_rejected")
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("native_output_directory_required")
    history = sorted(root.glob("native_ml_*.nc"))
    restarts = sorted(root.glob("grid_restart_ATMO_*.nc"))
    if not history or not restarts or len(history) + len(restarts) > MAX_FILES:
        raise ValueError("native_output_inventory")
    history_reports = [_inspect(path) for path in history]
    restart_reports = [_inspect(path) for path in restarts]
    times = [value for report in history_reports for value in report["times"]]
    expected_minimum = math.ceil(stop_seconds / output_seconds) + 1
    if len(times) < expected_minimum or any(
        not right > left for left, right in zip(times, times[1:])
    ):
        raise ValueError("native_history_time_coverage")
    required = {"u", "v", "w", "temp", "pres", "rho", "z_ifc", "z_mc"}
    available = {row["name"] for row in history_reports[-1]["variables"]}
    if not required.issubset(available) or (family == "hadley" and "q1" not in available):
        raise ValueError("native_history_field_coverage")
    total_values = sum(row["values"] for row in history_reports + restart_reports)
    return {
        "family": family,
        "history_files": history_reports,
        "restart_files": restart_reports,
        "time_samples": len(times),
        "values_checked": total_values,
        "_root": root,
        "_names": [path.name for path in history + restarts],
    }


def _compare_file(left: Path, right: Path, exact: bool) -> dict:
    _regular_netcdf(left)
    _regular_netcdf(right)
    maximum = 0.0
    values = 0
    with netCDF4.Dataset(left) as first, netCDF4.Dataset(right) as second:
        first.set_auto_mask(False)
        second.set_auto_mask(False)
        if set(first.variables) != set(second.variables):
            raise ValueError("native_output_schema_mismatch")
        if {key: len(value) for key, value in first.dimensions.items()} != {
            key: len(value) for key, value in second.dimensions.items()
        }:
            raise ValueError("native_output_dimension_mismatch")
        for name, variable in first.variables.items():
            peer = second[name]
            if variable.dimensions != peer.dimensions or variable.dtype != peer.dtype:
                raise ValueError("native_variable_schema_mismatch:" + name)
            pairs = (
                (np.asarray(variable[selector]), np.asarray(peer[selector]))
                for selector in _selectors(variable)
            )
            for actual, reference in pairs:
                values += actual.size
                if not np.isfinite(actual).all() or not np.isfinite(reference).all():
                    raise ValueError("native_nonfinite_value:" + name)
                if exact or variable.dtype.kind in "iu":
                    if not np.array_equal(actual, reference):
                        raise ValueError("native_exact_field_mismatch:" + name)
                elif not np.allclose(actual, reference, rtol=RTOL, atol=ATOL):
                    raise ValueError("native_full_field_mismatch:" + name)
                if actual.size:
                    maximum = max(
                        maximum,
                        float(np.max(np.abs(actual.astype(float) - reference.astype(float)))),
                    )
    return {"file": left.name, "values": values, "max_absolute_error": maximum}


def compare_runs(left: dict, right: dict, *, exact: bool = False) -> dict:
    if left["family"] != right["family"] or left["_names"] != right["_names"]:
        raise ValueError("native_run_inventory_mismatch")
    rows = [
        _compare_file(left["_root"] / name, right["_root"] / name, exact)
        for name in left["_names"]
    ]
    return {
        "exact": exact,
        "files": len(rows),
        "values": sum(row["values"] for row in rows),
        "max_absolute_error": max(row["max_absolute_error"] for row in rows),
    }


def science(root: Path, family: str) -> dict:
    with netCDF4.Dataset(root / "grid.nc") as grid:
        area = np.asarray(grid["cell_area"][:])
        longitude = np.asarray(grid["clon"][:])
        latitude = np.asarray(grid["clat"][:])
    masses = []
    tracer_masses = []
    changes = []
    initial_u = None
    samples = 0
    for path in sorted(root.glob("native_ml_*.nc")):
        with netCDF4.Dataset(path) as dataset:
            dataset.set_auto_mask(False)
            if not np.array_equal(dataset["clon"][:], longitude) or not np.array_equal(
                dataset["clat"][:], latitude
            ):
                raise ValueError("native_geometry_order")
            z_ifc = np.asarray(dataset["z_ifc"][:])
            volume = -np.diff(z_ifc, axis=0) * area[None, :]
            if not (volume > 0).all():
                raise ValueError("native_positive_volume")
            for step in range(len(dataset["time"])):
                rho = np.asarray(dataset["rho"][step])
                u = np.asarray(dataset["u"][step])
                if initial_u is None:
                    initial_u = u.copy()
                masses.append(float((rho * volume).sum()))
                changes.append(float(np.max(np.abs(u - initial_u))))
                if family == "hadley":
                    q = np.asarray(dataset["q1"][step])
                    tracer_masses.append(float((rho * volume * q).sum()))
                    if float(q.min()) < -1e-8 or float(q.max()) > 1.1:
                        raise ValueError("native_tracer_bounds")
                samples += 1
    if samples < 3 or masses[0] <= 0 or not all(value > 0 for value in masses):
        raise ValueError("native_science_coverage")
    mass_drift = max(abs(value / masses[0] - 1.0) for value in masses)
    if mass_drift > 1e-8 or max(changes) <= 1e-8:
        raise ValueError("native_science_invariant")
    result = {
        "family": family,
        "samples": samples,
        "area_m2": float(area.sum()),
        "mass_relative_drift": mass_drift,
        "state_evolved": True,
    }
    if family == "hadley":
        tracer_drift = max(abs(value / tracer_masses[0] - 1.0) for value in tracer_masses)
        if tracer_drift > 1e-8:
            raise ValueError("native_tracer_conservation")
        result["tracer_relative_drift"] = tracer_drift
    return result


def public(report: dict) -> dict:
    return {key: value for key, value in report.items() if not key.startswith("_")}
