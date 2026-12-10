#!/usr/bin/env python3
"""Promote the full Tucker workflow score while retaining kernel metrics."""
import json, math, stat
from pathlib import Path

receipt=Path("/tests/private-work/application-receipt.json")
metrics=Path("/logs/verifier/metrics.json")
ri,mi=receipt.stat(),metrics.stat()
if ri.st_uid!=0 or stat.S_IMODE(ri.st_mode)!=0o600 or not stat.S_ISREG(ri.st_mode):raise SystemExit("application_receipt_permissions")
r=json.loads(receipt.read_text());m=json.loads(metrics.read_text())
required=(r.get("correct") is True and r.get("timing_boundary")=="same_native_process_json_stage_io_fresh_runtime" and r.get("fresh_workflows")==4 and r.get("workflow_families")==2 and r.get("full_workflow_replays")==8 and r.get("rounds_per_replay")==3 and r.get("verified_full_tensor_values")==446976 and r.get("verified_contraction_stages")==72 and type(r.get("verified_stage_tensor_values")) is int and r["verified_stage_tensor_values"]>r["verified_full_tensor_values"] and r.get("private_material_read_denied") is True and r.get("baseline_material_read_execute_denied") is True and r.get("source_sealed_between_invocations") is True and r.get("untrusted_uid_observed")==r.get("untrusted_uid") and type(r.get("baseline_uid")) is int and r["baseline_uid"]!=r["untrusted_uid"] and r.get("rlimit_nproc")==128 and r.get("fresh_runtime_per_invocation") is True and r.get("source_frozen_before_timing") is True)
for key in ("runtime_seconds","baseline_seconds","speedup","reward"):
    required=required and isinstance(r.get(key),(int,float)) and not isinstance(r.get(key),bool) and math.isfinite(r[key]) and r[key]>=0
if not required:raise SystemExit("application_receipt_invalid")
legacy_keys=("case_count","unique_case_count","case_family_count","correct_case_count","deterministic_case_count","deterministic_replay_passed","runtime_seconds","baseline_runtime_seconds","speedup","reward","correctness_reward")
m["legacy_kernel_metrics"]={key:m.get(key) for key in legacy_keys if key in m}
m.update(application_correct=True,metric_scope=r["metric_scope"],timing_boundary=r["timing_boundary"],application_backend=r["backend"],fresh_workflows=4,workflow_families=2,full_workflow_replays=r["full_workflow_replays"],rounds_per_replay=3,verified_full_tensor_values=r["verified_full_tensor_values"],verified_stage_tensor_values=r["verified_stage_tensor_values"],verified_contraction_stages=r["verified_contraction_stages"],application_build_seconds=r["build_seconds"],baseline_application_build_seconds=r["baseline_build_seconds"],runtime_seconds=r["runtime_seconds"],baseline_runtime_seconds=r["baseline_seconds"],speedup=r["speedup"],reward=r["reward"],private_material_read_denied=True,baseline_material_read_execute_denied=True,source_sealed_between_invocations=True,untrusted_uid=r["untrusted_uid"],untrusted_uid_observed=r["untrusted_uid_observed"],baseline_uid=r["baseline_uid"],rlimit_nproc=128,participant_reported_metrics_trusted=False)
metrics.write_text(json.dumps(m,separators=(",",":"))+"\n");metrics.chmod(0o600)
Path("/logs/verifier/reward.json").write_text(json.dumps({"reward":r["reward"]},separators=(",",":"))+"\n")
Path("/logs/verifier/reward.txt").write_text(str(r["reward"])+"\n")
