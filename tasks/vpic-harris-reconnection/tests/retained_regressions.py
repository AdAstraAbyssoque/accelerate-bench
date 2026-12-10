"""Preserve the original VPIC public8/private8 V8 energy workloads without hashes."""
from pathlib import Path
import json
import math
import shutil

FLAGS = ['-O3', '-std=c++17', '-mavx2', '-mfma', '-fno-math-errno', '-pipe']
EDITABLE = Path('src/species_advance/standard/pipeline/energy_p_pipeline_v8.cc')
FIELDS = ('particles', 'repetitions', 'seed', 'voxels', 'qdt_2mc', 'mass',
          'position_scale', 'momentum_scale', 'field_scale')


def _load(path, profile):
    payload = json.loads(path.read_text())
    cases = payload.get('cases')
    if payload.get('profile') != profile or not isinstance(cases, list) or len(cases) != 8:
        raise ValueError('legacy_fixture_invalid')
    result = []
    for case in cases:
        if set(case) != {'case_id', 'family', *FIELDS}:
            raise ValueError('legacy_fixture_invalid')
        if case['family'] not in {'thermal_cloud', 'relativistic_beam'}:
            raise ValueError('legacy_fixture_invalid')
        if (type(case['particles']) is not int or case['particles'] % 8 or
                type(case['repetitions']) is not int or type(case['seed']) is not int):
            raise ValueError('legacy_fixture_invalid')
        result.append(case)
    return result


def _parse(value):
    fields = value.decode('ascii').split()
    if len(fields) != 7:
        raise ValueError('legacy_output_invalid')
    count = int(fields[0]); numbers = tuple(float(x) for x in fields[1:])
    if count <= 0 or any(not math.isfinite(x) for x in numbers):
        raise ValueError('legacy_output_invalid')
    return count, numbers


def _close(left, right):
    return left[0] == right[0] and all(
        abs(a-b) <= 5e-7 + 5e-10 * max(1., abs(b)) for a,b in zip(left[1], right[1]))


def _args(case):
    return [str(case[name]) for name in FIELDS]


def evaluate(root: Path, app, source: Path, private: bool):
    work = app.work / 'retained-regressions'
    work.mkdir(mode=0o711)
    include = work / 'include'; include.mkdir()
    kernel = work / 'kernel'; kernel.mkdir()
    shutil.copytree(source / 'src/util/v8', include / 'v8')
    shutil.copyfile(root / 'legacy/vpic_energy_abi.h', include / 'vpic_energy_abi.h')
    shutil.copyfile(root / 'legacy/vpic_energy_abi.h', kernel / 'spa_private.h')
    shutil.copyfile(root / 'legacy/vpic_energy_driver.cpp', work / 'driver.cpp')
    shutil.copyfile(root / 'legacy/vpic_energy_reference.cpp', work / 'reference.cpp')
    shutil.copyfile(source / EDITABLE, kernel / EDITABLE.name)
    candidate = work / 'candidate'; reference = work / 'reference'
    app.run(['g++', *FLAGS, '-I', include, '-I', kernel,
             work / 'driver.cpp', kernel / EDITABLE.name, '-o', candidate],
            work, 'legacy-build-candidate', timeout=300)
    app.run(['g++', *FLAGS, work / 'reference.cpp', '-o', reference],
            work, 'legacy-build-reference', timeout=300)
    # Freeze both binaries before any participant code executes. Each run gets
    # a separate writable cwd, so candidate code cannot replace the scalar
    # reference or poison a later case.
    from stock_quest_judge import permissions
    permissions(work, 0, False); work.chmod(0o711)
    runs=work/'runs';runs.mkdir(mode=0o711)
    def execute(binary,case,label,timed=False):
        cwd=runs/label;cwd.mkdir(mode=0o700)
        return app.capture([binary,*_args(case)],cwd,label,timeout=300,timed=timed)
    profiles = [('public', 2)]
    if private:
        profiles.append(('private', 3))
    reports = []
    for profile, repeats in profiles:
        cases = _load(root / f'legacy/{profile}_fixture.json', profile)
        for index, case in enumerate(cases):
            expected = _parse(execute(reference,case,f'legacy-{profile}-{index}-reference'))
            previous = None; samples = []
            for repeat in range(repeats):
                observed, seconds = execute(candidate,case,f'legacy-{profile}-{index}-{repeat}',timed=True)
                parsed = _parse(observed)
                if not _close(parsed, expected) or (previous is not None and parsed != previous):
                    raise ValueError('legacy_numerical_or_replay_mismatch')
                previous = parsed; samples.append(seconds)
            reports.append({'profile': profile, 'case': index, 'family': case['family'],
                            'repetitions_preserved': case['repetitions'], 'samples': samples,
                            'correct': True})
    public_count = sum(row['profile'] == 'public' for row in reports)
    private_count = sum(row['profile'] == 'private' for row in reports)
    if public_count != 8 or private_count != (8 if private else 0):
        raise ValueError('legacy_case_count_mismatch')
    return {'correct': True, 'original_public_cases_preserved': public_count,
            'original_private_cases_preserved': private_count,
            'case_count': len(reports), 'deterministic_replay_passed': True,
            'identity_hash_gates_used': False, 'rows': reports}
