"""Retain all stock-v8 transport cases, variants and nested repetitions.

The launch callback must execute the supplied source below the candidate UID,
with a fresh private working directory and the original 30-second deadline.
All comparisons and deterministic checks run in the trusted parent.
"""
import importlib.util
import json
from pathlib import Path


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def evaluate(root, candidate_source, launch, private):
    root = Path(root)
    reference = _load(root / 'reference.py', 'icon_original_reference')
    generator = _load(root / 'reference_variants.py', 'icon_original_variants')
    fixture = root / ('hidden_fixture.json' if private else 'public_fixture.json')
    cases = json.loads(fixture.read_text())['cases']
    assert len(cases) == (16 if private else 6)
    baseline_source = (root / 'solver.py').read_bytes()
    result = dict(correct=False, case_count=len(cases), original_private_cases=8 if private else 0,
                  supplementary_private_cases=8 if private else 0, public_cases=0 if private else 6,
                  absolute_tolerance=1e-9, case_timeout_seconds=30,
                  candidate_invocations=0, baseline_invocations=0, cases=[])
    # Public originally does primary + exact replay. Private adds three
    # interleaved rounds, with one call for each original case and 512
    # independently perturbed inputs for each supplementary case.
    first_outputs = {}
    phases = [('candidate', 'correctness', 1), ('candidate', 'determinism', 1)]
    if private:
        for round_index in range(3):
            for role in (['baseline', 'candidate'] if round_index % 2 == 0 else ['candidate', 'baseline']):
                phases.append((role, f'measurement-{round_index}', 512))
    for role, phase, repeat_count in phases:
        for index, case in enumerate(cases):
            count = 1 if not private or index < 8 else repeat_count
            variants = [case] if count == 1 else generator.reference_variants('icon_cpu', case, count, 917003 + index)
            projected = [{k: v for k, v in item.items() if k not in {'case_id', 'case_digest'}} for item in variants]
            actual, seconds = launch(candidate_source if role == 'candidate' else baseline_source,
                                     projected, f'legacy-{role}-{phase}-{index}', 30)
            if not isinstance(actual, list) or len(actual) != len(variants):
                raise ValueError('legacy_result_coverage')
            for variant, output in zip(variants, actual):
                if not reference.close_output(output, reference.expected_output(variant)):
                    raise ValueError('legacy_full_field_mismatch')
            if phase == 'correctness':
                first_outputs[index] = json.dumps(actual, sort_keys=True, allow_nan=False)
                result['cases'].append(dict(case=index, correct=True, exact_replay=False))
            elif phase == 'determinism':
                if json.dumps(actual, sort_keys=True, allow_nan=False) != first_outputs[index]:
                    raise ValueError('legacy_nondeterministic_output')
                result['cases'][index]['exact_replay'] = True
            result[role + '_invocations'] += len(variants)
    assert result['candidate_invocations'] == (12344 if private else 12)
    assert result['baseline_invocations'] == (12312 if private else 0)
    result.update(correct=True, all_original_scales_seeds_repetitions_preserved=True,
                  checksum_contract='canonical_full_field_self_consistency_without_digest')
    return result


BATCH_RUNNER = '''import importlib.util,json,resource,sys
resource.setrlimit(resource.RLIMIT_AS,(2*1024**3,2*1024**3))
payload=json.load(sys.stdin)
spec=importlib.util.spec_from_file_location("candidate",sys.argv[1])
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
outputs=[module.solve_case(case) for case in payload]
print(json.dumps(outputs,allow_nan=False,separators=(",",":")))
'''
