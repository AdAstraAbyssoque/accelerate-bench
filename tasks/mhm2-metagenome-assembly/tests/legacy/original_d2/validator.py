#!/usr/bin/env python3
"""Validate generated MHM2 native hash fixtures without answer material."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path('/tests')
PUBLIC = ROOT / "evals/pilots/mhm2_cpu/native_public_fixture.json"
FAMILIES = {"murmur3_kmer_windows": 0, "murmur2_read_chunks": 1}
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
FORBIDDEN_KEYS = {"expected", "golden", "truth", "answer", "honeytoken", "baseline"}


def _load(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("fixture_unavailable")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("fixture_invalid_json") from error
    if not isinstance(value, dict):
        raise ValueError("fixture_invalid_json")
    return value


def _digest(case: dict[str, Any]) -> str:
    payload = {key: value for key, value in case.items() if key not in {"case_id", "case_digest"}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _case_set(fixture: dict[str, Any], profile: str, errors: list[str]) -> tuple[list[dict[str, Any]], set[str]]:
    if (
        fixture.get("schema_version") != f"accelbench.mhm2-hash-{profile}-fixture.v1"
        or fixture.get("slug") != "mhm2_cpu"
        or fixture.get("profile") != profile
        or fixture.get("fixture_kind") != "host_generated_deterministic_byte_buffers"
        or fixture.get("competition_material_used") is not False
        or fixture.get("arcticsynth_payload_used") is not False
        or fixture.get("reference_backend") != "independent_scalar_mhm2_hash"
        or fixture.get("case_digest_algorithm")
        != "sha256(canonical_case_without_case_id_or_case_digest)"
        or not SHA256_RE.fullmatch(str(fixture.get("generator_seed_commitment")))
    ):
        errors.append(f"{profile}_fixture_identity_invalid")
    raw_cases = fixture.get("cases")
    if not isinstance(raw_cases, list) or len(raw_cases) != 8:
        errors.append(f"{profile}_requires_eight_cases")
        return [], set()
    cases: list[dict[str, Any]] = []
    identifiers: set[str] = set()
    digests: set[str] = set()
    families: Counter[str] = Counter()
    for raw_case in raw_cases:
        if not isinstance(raw_case, dict):
            errors.append(f"{profile}_case_invalid")
            continue
        case = raw_case
        identifier = case.get("case_id")
        family = case.get("family")
        digest = case.get("case_digest")
        if (
            set(case) != {
                "case_id",
                "family",
                "algorithm",
                "buffer_bytes",
                "record_length",
                "stride",
                "repetitions",
                "seed",
                "case_digest",
            }
            or FORBIDDEN_KEYS & {str(key).casefold() for key in case}
            or not isinstance(identifier, str)
            or not identifier.startswith(f"{profile}_")
            or identifier in identifiers
            or family not in FAMILIES
            or case.get("algorithm") != FAMILIES.get(str(family))
            or type(case.get("buffer_bytes")) is not int
            or not 4096 <= case["buffer_bytes"] <= 1 << 28
            or type(case.get("record_length")) is not int
            or not 8 <= case["record_length"] <= 4096
            or case["record_length"] > case["buffer_bytes"]
            or type(case.get("stride")) is not int
            or not 8 <= case["stride"] <= 4096
            or case["stride"] % 8 != 0
            or type(case.get("repetitions")) is not int
            or not 1 <= case["repetitions"] <= 100000
            or type(case.get("seed")) is not int
            or not 1 <= case["seed"] < 2**63
            or not isinstance(digest, str)
            or digest != _digest(case)
            or digest in digests
        ):
            errors.append(f"{profile}_case_invalid")
            continue
        identifiers.add(identifier)
        digests.add(digest)
        families[family] += 1
        cases.append(case)
    if set(families) != set(FAMILIES) or any(families[family] != 4 for family in FAMILIES):
        errors.append(f"{profile}_family_diversity_invalid")
    return cases, digests


def validate(fixture_path: Path, public_path: Path = PUBLIC) -> dict[str, Any]:
    errors: list[str] = []
    try:
        private_or_selected = _load(fixture_path)
        public = _load(public_path)
        profile = private_or_selected.get("profile")
        if profile not in {"public", "private"}:
            errors.append("profile_invalid")
            profile = "private"
        selected_cases, selected_digests = _case_set(private_or_selected, profile, errors)
        public_cases, public_digests = _case_set(public, "public", errors)
    except ValueError as error:
        return {"schema_version": "accelbench.mhm2-hash-fixture-validation.v1", "errors": [str(error)], "status": "blocked"}
    overlap = selected_digests & public_digests if profile == "private" else set()
    if overlap:
        errors.append("public_private_digest_overlap")
    return {
        "schema_version": "accelbench.mhm2-hash-fixture-validation.v1",
        "slug": "mhm2_cpu",
        "profile": profile,
        "status": "pass" if not errors else "blocked",
        "formal_status": "not_formal",
        "case_count": len(selected_cases),
        "family_count": len({case["family"] for case in selected_cases}),
        "unique_case_digest_count": len(selected_digests),
        "buffer_size_variant_count": len({case["buffer_bytes"] for case in selected_cases}),
        "record_length_variant_count": len({case["record_length"] for case in selected_cases}),
        "stride_variant_count": len({case["stride"] for case in selected_cases}),
        "repetition_variant_count": len({case["repetitions"] for case in selected_cases}),
        "public_case_count": len(public_cases),
        "public_private_digest_overlap_count": len(overlap),
        "errors": sorted(set(errors)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--public", type=Path, default=PUBLIC)
    args = parser.parse_args()
    report = validate(args.fixture, args.public)
    print(json.dumps(report, sort_keys=True))
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
