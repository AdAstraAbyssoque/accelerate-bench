#!/usr/bin/env python3
from __future__ import annotations
import importlib.util,json,shutil,tempfile
from pathlib import Path
here=Path(__file__).resolve().parent;app=here.parent
spec=importlib.util.spec_from_file_location('public_smo_runtime',here/'native_runtime.py')
assert spec and spec.loader
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
fixture,cases=runtime.load_fixture(here/'public_fixture.json','public')
with tempfile.TemporaryDirectory(prefix='thundersvm-public-smo-') as td:
 root=Path(td);projection=root/'submission/src/thundersvm/kernel';projection.mkdir(parents=True)
 shutil.copyfile(app/'src/thundersvm/kernel/smo_kernel.cpp',projection/'smo_kernel.cpp')
 build=runtime.build_submission(root/'submission',vendor_root=here/'vendor',work_root=root/'build')
 result=runtime.run_cases(build,cases,profile='public',run_root=root/'runs')
if not result['all_cases_passed'] or not result['deterministic_replay_passed'] or result['correct_case_count']!=8:raise SystemExit('public SMO regressions failed')
print(json.dumps({'schema':'accelbench.thundersvm-public-smo-result.v1','case_count':result['case_count'],'correct_case_count':result['correct_case_count'],'family_count':result['case_family_count'],'deterministic_replay':result['deterministic_replay_passed'],'timing_source':result['timing_source']}))
print('public ThunderSVM SMO regressions passed: 8/8')
