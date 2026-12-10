#!/usr/bin/env python3
"""Negative controls for full-output and restart validation."""
from __future__ import annotations

import importlib.util
import gzip
import io
import tarfile
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("lammps_hidden_eval", "/tests/hidden_eval.py")
assert spec is not None and spec.loader is not None
evaluator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluator)


def dump_frame(step: int, x1: float, x2: float) -> str:
    return (
        f"ITEM: TIMESTEP\n{step}\nITEM: NUMBER OF ATOMS\n2\n"
        "ITEM: BOX BOUNDS pp pp pp\n0 10\n0 10\n0 10\n"
        "ITEM: ATOMS id type x y z vx vy vz\n"
        f"1 1 {x1} 0 0 0.1 0.2 0.3\n"
        f"2 1 {x2} 1 1 -0.1 -0.2 -0.3\n"
    )


def data_file(x1: float, x2: float) -> str:
    body = (
        "LAMMPS data file via write_data\n\n2 atoms\n1 atom types\n\n"
        "0 10 xlo xhi\n0 10 ylo yhi\n0 10 zlo zhi\n\n"
        "Atoms # atomic\n\n"
        f"1 1 {x1} 0 0 0 0 0\n2 1 {x2} 1 1 0 0 0\n\n"
        "Velocities\n\n1 0.1 0.2 0.3\n2 -0.1 -0.2 -0.3\n"
    )
    return body + ("# bounded padding\n" * 80)


with tempfile.TemporaryDirectory(prefix="artifact-guards-") as temporary:
    root = Path(temporary)
    complete = root / "complete.dump"
    missing_middle = root / "missing-middle.dump"
    complete.write_text(
        dump_frame(0, 0.0, 2.0) + dump_frame(80, 0.5, 2.5) + dump_frame(160, 1.0, 3.0),
        encoding="utf-8",
    )
    missing_middle.write_text(dump_frame(0, 0.0, 2.0) + dump_frame(160, 1.0, 3.0), encoding="utf-8")
    assert not evaluator.dumps_match(complete, missing_middle), "missing middle trajectory frame accepted"

    expected_data = root / "expected.data"
    permuted_data = root / "permuted.data"
    expected_data.write_text(data_file(1.0, 3.0), encoding="utf-8")
    permuted_data.write_text(data_file(3.0, 1.0), encoding="utf-8")
    assert not evaluator.data_match(expected_data, permuted_data), "permuted atom coordinates accepted"

    damaged = root / "damaged.restart"
    damaged.write_bytes(b"not-a-lammps-restart\n" * 128)
    try:
        evaluator.restart_rows(damaged, root / "restart-probe")
    except evaluator.EvaluationError as error:
        assert str(error) == "restart_unreadable", str(error)
    else:
        raise AssertionError("damaged checkpoint accepted")

    # A PAX long-name record is internal tar metadata and can be consumed
    # before TarFile yields a logical member.  The gzip budget must fire first.
    compressed_bomb = root / "pax-longname-bomb.tar.gz"
    with tarfile.open(compressed_bomb, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        payload = b"A" * 4096
        member = tarfile.TarInfo("lammps/" + "long-name-" * 30)
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    try:
        evaluator.safe_extract(compressed_bomb, root / "bomb-output", inflated_maximum=1024)
    except evaluator.EvaluationError as error:
        assert str(error) == "submission_archive_rejected", str(error)
    else:
        raise AssertionError("compressed expansion bomb accepted")

    directory_bomb = root / "directory-count-bomb.tar.gz"
    with tarfile.open(directory_bomb, "w:gz") as archive:
        for index in range(4):
            member = tarfile.TarInfo(f"lammps/empty-{index}")
            member.type = tarfile.DIRTYPE
            archive.addfile(member)
    try:
        evaluator.safe_extract(directory_bomb, root / "directory-bomb-output", member_maximum=3)
    except evaluator.EvaluationError as error:
        assert str(error) == "submission_archive_rejected", str(error)
    else:
        raise AssertionError("empty-directory member flood accepted")

    replay_a = root / "replay-a"
    replay_b = root / "replay-b"
    replay_a.mkdir()
    replay_b.mkdir()
    dump_a = replay_a / "trajectory.dump"
    dump_b = replay_b / "trajectory.dump"
    dump_a.write_text(dump_frame(0, 1.0, 3.0) + dump_frame(80, 1.5, 3.5), encoding="utf-8")
    dump_b.write_text(dump_frame(0, 1.0000001, 3.0) + dump_frame(80, 1.5, 3.5), encoding="utf-8")
    data_a = replay_a / "final.data"
    data_b = replay_b / "final.data"
    data_a.write_text(data_file(1.0, 3.0), encoding="utf-8")
    data_b.write_text(data_file(1.0000001, 3.0), encoding="utf-8")
    receipt_a = {"case": ([[0.0, 2.0, 1.0, -1.0, 1.0, 0.0, 0.0]], dump_a, data_a, [[1.0, 2.0, 1.0, -1.0, 1.0, 0.0, 0.0]])}
    receipt_b = {"case": ([[0.0, 2.0, 1.0000001, -1.0, 1.0, 0.0, 0.0]], dump_b, data_b, [[1.0, 2.0, 1.0000001, -1.0, 1.0, 0.0, 0.0]])}
    assert evaluator.profiles_match(receipt_a, receipt_b), "control perturbation exceeded scientific tolerance"
    assert not evaluator.profiles_exact(receipt_a, receipt_b), "within-tolerance candidate replay perturbation accepted"

print("artifact guard negative controls: passed")
