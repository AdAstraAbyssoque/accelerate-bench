#!/usr/bin/env python3
"""QuEST's retained numerical tests with unprivileged native execution."""
import argparse
import json
import copy
import os
from pathlib import Path
import shutil
import stat
import statistics
import random
import secrets
import tempfile

from stock_python_judge import load, protect_shared_scratch
from stock_native_process import NativeProcess


def permissions(root, uid, writable):
    """No candidate process is alive while ownership is changed."""
    for current, directories, files in os.walk(root, followlinks=False):
        for path in [Path(current), *(Path(current) / name for name in directories + files)]:
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode):
                if not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError('native_build_failed')
                os.lchown(path, 0, 0)
                continue
            if not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
                raise ValueError('native_build_failed')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fchown(fd, uid, uid)
                mode = 0o755 if stat.S_ISDIR(metadata.st_mode) or metadata.st_mode & 0o111 else 0o644
                os.fchmod(fd, mode if writable else mode & ~0o222)
            finally:
                os.close(fd)


class Engine:
    def __init__(self, root, work):
        self.root, self.work = root, work
        self.runtime = load(root / 'quest_runtime.py', 'stock_quest_runtime')
        self.runtime.subprocess = NativeProcess(self.prepare, self.finish)
        self.original_build = self.runtime.build_submission
        self.runtime.build_submission = self.build
        self.original_run = self.runtime.run_cases
        self.runtime.run_cases = self.run
        self.original_parse = self.runtime._parse_runner_output
        self.runtime._parse_runner_output = self.parse_output
        self.fingerprints = []
        self.last_run = None
        self.built = {}
        self.building = None

    def run(self, *args, **kwargs):
        self.fingerprints = []
        self.last_run = self.original_run(*args, **kwargs)
        return self.last_run

    def parse_output(self, *args, **kwargs):
        parsed = self.original_parse(*args, **kwargs)
        self.fingerprints.append(parsed[0])
        return parsed

    def prepare(self, cwd):
        current = cwd.parent
        while current != self.work.parent:
            if not current.is_relative_to(self.work):
                raise ValueError('native_work_boundary')
            current.chmod(0o711)
            current = current.parent
        permissions(self.building if self.building is not None else cwd, 65534, True)

    def finish(self, cwd):
        if self.building is None:
            os.chown(cwd, 0, 0)
            cwd.chmod(0o700)

    def build(self, app, *, source_archive, runner_source, work_root):
        key = str(app)
        if key in self.built:
            return self.built[key]
        # The trusted runner must be readable to the compiler without granting
        # access to its parent directory containing hidden fixtures.
        runner = self.work / 'trusted_runner.cpp'
        if not runner.exists():
            shutil.copyfile(runner_source, runner)
            runner.chmod(0o444)
        self.building = work_root
        try:
            built = self.original_build(app, source_archive=source_archive,
                                        runner_source=runner, work_root=work_root)
            permissions(work_root, 0, False)
            self.built[key] = built
            return built
        finally:
            self.building = None


def evaluate_hidden(root, app):
    protect_shared_scratch()
    root.chmod(0o700)
    result = dict(correct=False, reward=0.0, case_count=8, correct_case_count=0,
                  evaluated_case_count=0, participant_reported_metrics_trusted=False,
                  timing_source='judge_parent_full_process_wall', deterministic_replay_passed=False)
    with tempfile.TemporaryDirectory(prefix='quest-hidden-', dir='/tmp') as temporary:
        work = Path(temporary)
        work.chmod(0o711)
        engine = Engine(root, work)
        original = load(root / 'source_tests/hidden_eval.py', 'retained_quest_hidden')
        original._module = lambda path: engine.runtime
        times = {'baseline': [], 'candidate': []}
        try:
            # Keep every original D2 case and its original golden check.
            for label in ('candidate', 'baseline'):
                row = original.evaluate(root / 'baseline' if label == 'baseline' else app,
                    root / 'source_tests', root, root / 'quest-v4.2.0.tar.gz',
                    root / 'quest_runner.cpp', work / f'{label}-original')
                if label == 'candidate' and engine.last_run:
                    result.update(evaluated_case_count=engine.last_run['case_count'],
                                  correct_case_count=engine.last_run['correct_case_count'])
                if row.get('correct') is not True:
                    raise ValueError(row.get('failure_reason', 'judge_failed'))
            cases = json.loads((root / 'source_tests/private_d2_manifest.json').read_text())['cases']
            variants = copy.deepcopy(cases)
            seed = secrets.randbits(128)
            rng = random.Random(seed)
            for case in variants:
                permutation = list(range(case['qubits']))
                rng.shuffle(permutation)
                for gate in case['gates']:
                    for key in ('controls', 'targets'):
                        if key in gate:
                            gate[key] = [permutation[q] for q in gate[key]]
            # Qubit relabeling preserves the original circuit's repetition
            # behavior, gates, dimensions and workload count while changing
            # output fingerprints. The private seed is operator-only evidence.
            private_log = Path('/logs/verifier/private-measurement.json')
            private_log.write_text(json.dumps({'seed': seed, 'cases': variants}) + '\n')
            # The small public Python reference executes the circuit once;
            # scaled private circuits execute it hundreds of times. Derive
            # new private fingerprints from the frozen pristine native build,
            # which just passed every retained golden test. The zero sentinel
            # asks the original parser to collect outputs; its correctness
            # count is deliberately ignored for this reference-generation run.
            engine.run(engine.built[str(root / 'baseline')], variants,
                       expected_fingerprints=['sha256:' + '0' * 64] * len(variants),
                       run_root=work / 'generate-reference')
            expected = list(engine.fingerprints)
            if len(expected) != 8:
                raise ValueError('judge_failed')
            for sample in range(3):
                for label in ('baseline', 'candidate') if sample % 2 == 0 else ('candidate', 'baseline'):
                    built = engine.built[str(root / 'baseline' if label == 'baseline' else app)]
                    row = engine.run(built, variants, expected_fingerprints=expected,
                                     run_root=work / f'{label}-{sample}')
                    if row['correct_case_count'] != 8:
                        raise ValueError('correctness_failed')
                    times[label].append(row['runtime_seconds'])
            baseline, runtime = statistics.median(times['baseline']), statistics.median(times['candidate'])
            result.update(correct=True, correct_case_count=8, evaluated_case_count=8,
                          unique_case_count=8, case_family_count=2, deterministic_replay_passed=True,
                          baseline_seconds=baseline, runtime_seconds=runtime, speedup=baseline/runtime,
                          reward=max(0.0, min(1.0, 1-runtime/baseline)), timing_samples=times,
                          measurement_variant_count=8,
                          failure_reason=None)
        except Exception as exc:
            Path('/logs/verifier/private-diagnostic.txt').write_text(repr(exc) + '\n')
            reason = str(exc)
            if reason not in {'correctness_failed', 'build_failed', 'judge_failed'}:
                reason = 'judge_failed'
            result['failure_reason'] = reason
    return result


def evaluate_public(archive, root):
    from archive_intake import extract_archive, ArchiveRejected
    protect_shared_scratch()
    result = dict(schema='accelbench.public-result.v2', profile='public', correct=False,
                  reward=0.0, public_correctness_reward=0.0, case_count=8,
                  unique_case_count=8, case_family_count=2, correct_case_count=0,
                  deterministic_replay_passed=False, participant_reported_metrics_trusted=False)
    try:
        with tempfile.TemporaryDirectory(prefix='quest-public-', dir='/tmp') as temporary:
            work = Path(temporary)
            work.chmod(0o711)
            extract_archive(archive, work / 'submission')
            engine = Engine(root, work)
            runtime = engine.runtime
            cases = runtime.validate_fixture(runtime.load_json(root / 'public_fixture.json'), profile='public')
            reference = load(root / 'reference.py', 'retained_quest_reference')
            expected = [reference.expected_fingerprint(case) for case in cases]
            build = engine.build(work / 'submission', source_archive=root / 'quest-v4.2.0.tar.gz',
                                 runner_source=root / 'quest_runner.cpp', work_root=work / 'build')
            times = []
            for sample in range(2):
                row = runtime.run_cases(build, cases, expected_fingerprints=expected,
                                        run_root=work / f'runs-{sample}')
                if row['correct_case_count'] != 8:
                    raise ValueError('correctness_failed')
                times.append(row['runtime_seconds'])
            result.update(correct=True, public_correctness_reward=1.0, correct_case_count=8,
                          deterministic_replay_passed=True, runtime_seconds=statistics.median(times),
                          failure_reason=None, error_category=None)
    except Exception as exc:
        reason = str(exc)
        if not isinstance(exc, ArchiveRejected) and reason not in {'correctness_failed','native_build_failed','native_run_failed'}:
            reason = 'public_evaluation_failed'
        result.update(failure_reason=reason, error_category=reason)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path, nargs='?')
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    if args.archive:
        result = evaluate_public(args.archive, root)
    else:
        result = evaluate_hidden(root, Path('/app'))
        logs = Path('/logs/verifier')
        logs.mkdir(parents=True, exist_ok=True)
        (logs / 'metrics.json').write_text(json.dumps(result, allow_nan=False) + '\n')
        (logs / 'reward.txt').write_text(str(result['reward']) + '\n')
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
