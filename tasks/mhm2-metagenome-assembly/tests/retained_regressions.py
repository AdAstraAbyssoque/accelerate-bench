"""Run the original MHM2 hash public/private workloads without reducing them."""
from pathlib import Path


def _module(root):
    import stock_header_judge as judge
    return judge


def evaluate(root: Path, app, source: Path, private: bool):
    judge = _module(root)
    if private:
        result = judge.evaluate(root, app=source)
        if (result.get('correct') is not True or result.get('original_public_cases_preserved') != 8 or
                result.get('case_count') != 16 or result.get('evaluated_case_count') != 16 or
                result.get('deterministic_replay_passed') is not True):
            raise ValueError('legacy_numerical_or_replay_mismatch')
        return result

    work = app.work / 'legacy-public-engine'
    work.mkdir(mode=0o711)
    engine = judge.Engine(root, work)
    candidate = engine.build((source / 'src/hash_funcs.c').read_bytes(), 'candidate-build')
    observations = {}
    rows = engine.public_cases()
    if len(rows) != 8:
        raise ValueError('legacy_public_case_count')
    for sample in range(2):
        for index, (_, data, expected) in enumerate(rows):
            value, _ = engine.run(candidate, data, f'public-{sample}-{index}')
            judge.check_replay(observations, data, value, 'mhm2_cpu')
            if not engine.module._compare_output(value, expected):
                raise ValueError('legacy_numerical_or_replay_mismatch')
    return dict(correct=True, public_cases=8, private_cases=0,
                original_test_semantics_preserved=True,
                deterministic_replay_passed=True, samples=2)
