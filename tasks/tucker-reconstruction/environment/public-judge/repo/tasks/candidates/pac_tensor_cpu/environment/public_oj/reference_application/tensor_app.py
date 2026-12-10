"""Complete Tucker compression and TAPP reconstruction workflow."""
from __future__ import annotations
import ctypes, math
from pathlib import Path
from typing import Any
import numpy as np

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / ".build/libtensor_app.so"

def _library():
    library = ctypes.CDLL(str(LIBRARY)); function = library.accelbench_tapp_contract
    i64p = ctypes.POINTER(ctypes.c_int64); dp = ctypes.POINTER(ctypes.c_double)
    function.argtypes = [ctypes.c_int,i64p,i64p,dp,ctypes.c_int,i64p,i64p,dp,ctypes.c_int,i64p,i64p,dp,i64p,i64p,i64p]
    function.restype = ctypes.c_int
    return function

def _mode_product(tensor: np.ndarray, matrix: np.ndarray, mode: int) -> np.ndarray:
    return np.ascontiguousarray(np.moveaxis(np.tensordot(matrix, tensor, axes=(1, mode)), 0, mode), dtype=np.float64)

def _hosvd(image: np.ndarray, ranks: tuple[int, ...]) -> tuple[np.ndarray, list[np.ndarray]]:
    factors = []
    for mode, rank in enumerate(ranks):
        unfolding = np.moveaxis(image, mode, 0).reshape(image.shape[mode], -1)
        left, _, _ = np.linalg.svd(unfolding, full_matrices=False)
        factors.append(np.ascontiguousarray(left[:, :rank], dtype=np.float64))
    core = np.ascontiguousarray(image, dtype=np.float64)
    for mode, factor in enumerate(factors): core = _mode_product(core, factor.T, mode)
    return core, factors

def _tapp_product(function, a, b, idx_a, idx_b, idx_d):
    extents = {label: extent for label, extent in zip(idx_a, a.shape)}
    for label, extent in zip(idx_b, b.shape):
        if label in extents and extents[label] != extent: raise ValueError("inconsistent_contracted_extent")
        extents[label] = extent
    d = np.empty(tuple(extents[label] for label in idx_d), dtype=np.float64)
    def i64(values): return (ctypes.c_int64 * len(values))(*map(int, values))
    ea, eb, ed = i64(a.shape), i64(b.shape), i64(d.shape)
    sa = i64(tuple(s // a.itemsize for s in a.strides)); sb = i64(tuple(s // b.itemsize for s in b.strides)); sd = i64(tuple(s // d.itemsize for s in d.strides))
    ia, ib, id_ = i64(idx_a), i64(idx_b), i64(idx_d); dp = ctypes.POINTER(ctypes.c_double)
    error = function(a.ndim,ea,sa,a.ctypes.data_as(dp),b.ndim,eb,sb,b.ctypes.data_as(dp),d.ndim,ed,sd,d.ctypes.data_as(dp),ia,ib,id_)
    if error != 0: raise RuntimeError(f"tapp_contraction_failed_{error}")
    return d

def _reconstruct(function, core, factors):
    result = core; labels = list(range(core.ndim)); stages = []
    for mode, factor in enumerate(factors):
        new_label = core.ndim + mode; output = [new_label if label == mode else label for label in labels]
        result = _tapp_product(function, result, factor, labels, [new_label, mode], output)
        labels = output
        # The evaluator checks every complete intermediate tensor.  This is
        # an evidence protocol, not a required implementation structure: an
        # optimized implementation may fuse contractions and materialize the
        # three logical stage results only for its response.
        stages.append(result.tolist())
    return result, stages

def run_workflow(case: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(case, dict): raise ValueError("invalid_case")
    image = np.asarray(case.get("image"), dtype=np.float64)
    if image.ndim != 3 or any(size <= 0 for size in image.shape) or image.size > 2_000_000 or not np.isfinite(image).all(): raise ValueError("invalid_image")
    image = np.ascontiguousarray(image); raw_ranks = case.get("ranks"); repetitions = case.get("repetitions")
    if not isinstance(raw_ranks,list) or len(raw_ranks)!=image.ndim or any(type(r) is not int or r<1 or r>image.shape[i] for i,r in enumerate(raw_ranks)) or type(repetitions) is not int or not 1<=repetitions<=32: raise ValueError("invalid_workflow_parameters")
    function = _library(); reconstructed = core = factors = None; rounds = []
    for _ in range(repetitions):
        core, factors = _hosvd(image, tuple(raw_ranks)); reconstructed, stages = _reconstruct(function, core, factors)
        rounds.append({"stages":stages})
    difference = reconstructed-image; input_norm=float(np.linalg.norm(image.ravel())); relative_error=float(np.linalg.norm(difference.ravel())/max(input_norm,np.finfo(np.float64).tiny)); compressed=int(core.size+sum(f.size for f in factors))
    return {"reconstructed":reconstructed.tolist(),"rounds":rounds,"shape":list(image.shape),"core_shape":list(core.shape),"factor_shapes":[list(f.shape) for f in factors],"input_values":int(image.size),"compressed_values":compressed,"compression_ratio":float(image.size/compressed),"frobenius_l2":float(np.linalg.norm(reconstructed.ravel())),"relative_error":relative_error,"repetitions":repetitions,"contraction_stages":sum(len(item["stages"]) for item in rounds),"finite":bool(math.isfinite(relative_error) and np.isfinite(reconstructed).all())}
