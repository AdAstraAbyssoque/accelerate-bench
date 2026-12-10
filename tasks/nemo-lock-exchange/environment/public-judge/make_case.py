"""Create verifier-owned bounded LOCK_EXCHANGE workflows."""
from __future__ import annotations

from pathlib import Path
import re
import shutil
import stat

COMMON = (
    "axis_def_nemo.xml",
    "context_nemo.xml",
    "domain_def_nemo.xml",
    "field_def_nemo-oce.xml",
    "file_def_nemo-oce.xml",
    "grid_def_nemo.xml",
    "iodef.xml",
    "namelist_ref",
)
VARIANTS = (
    "FCT2_flux_ubs",
    "FCT4_flux_cen2",
    "FCT2_vect_een",
    "FCT4_vect_ens",
)


def recipes(private: bool) -> list[dict]:
    values = [
        {"variant": "FCT2_flux_ubs", "steps": 20, "checkpoint": 10},
        {"variant": "FCT4_flux_cen2", "steps": 24, "checkpoint": 12},
    ]
    if private:
        values += [
            {"variant": "FCT2_vect_een", "steps": 22, "checkpoint": 11},
            {"variant": "FCT4_vect_ens", "steps": 26, "checkpoint": 13},
        ]
    return values


def _copy_regular(source: Path, destination: Path) -> None:
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("workflow_input_nonregular")
    shutil.copyfile(source, destination)


def create(
    inputs: Path,
    destination: Path,
    recipe: dict,
    *,
    start: int = 1,
    restart_prefix: str | None = None,
) -> str:
    variant = recipe["variant"]
    if variant not in VARIANTS:
        raise ValueError("application_variant_rejected")
    steps = recipe["steps"]
    checkpoint = recipe["checkpoint"]
    if type(steps) is not int or type(checkpoint) is not int or not 4 <= checkpoint < steps <= 100:
        raise ValueError("application_recipe_rejected")
    destination.mkdir(mode=0o700)
    for name in COMMON:
        _copy_regular(inputs / name, destination / name)
    _copy_regular(inputs / ("namelist_" + variant + "_cfg"), destination / "namelist_cfg")
    experiment = "IA_" + variant
    path = destination / "namelist_cfg"
    text = path.read_text()
    match = re.search(r'(?m)^\s*cn_exp\s*=.*$', text)
    if match is None:
        raise ValueError("namelist_contract_missing")
    restart = restart_prefix is not None
    run_fields = (
        f'   cn_exp       = "{experiment}"\n'
        f"   nn_it000     = {start}\n"
        f"   nn_stock     = {checkpoint}\n"
        f"   nn_write     = {checkpoint}\n"
        f"   ln_rstart    = {'.true.' if restart else '.false.'}\n"
        f"   nn_rstctl    = {1 if restart else 0}\n"
        f'   cn_ocerst_in = "{restart_prefix or "restart"}"'
    )
    text = text[: match.start()] + run_fields + text[match.end() :]
    substitutions = {"nn_itend": steps}
    for key, value in substitutions.items():
        text, count = re.subn(rf"(?m)^(\s*{key}\s*=)\s*[^!\n]+", rf"\g<1> {value} ", text, count=1)
        if count != 1:
            raise ValueError("namelist_contract_missing:" + key)
    path.write_text(text)
    return experiment
