"""Every original tracer-advection fixture, scale, repetition and numeric gate."""
import importlib.util
import json
import math
import shutil
import stat


def evaluate(root, source, work, private, app):
    spec=importlib.util.spec_from_file_location('mpas_reference',root/'legacy/reference.py')
    reference=importlib.util.module_from_spec(spec);spec.loader.exec_module(reference)
    files=['original_private_fixture.json','supplementary_private_fixture.json'] if private else ['public_fixture.json']
    cases=[]
    for name in files:cases.extend(json.loads((root/'legacy'/name).read_text())['cases'])
    build=work/'legacy-build';build.mkdir()
    for name in ['mpas_native_support.F90','mpas_tracer_driver.F90']:shutil.copyfile(root/'legacy'/name,build/name)
    shutil.copyfile(source/'src/operators/mpas_tracer_advection_std.F',build/'mpas_tracer_advection_std.F')
    app.run(['gfortran','-O3','-cpp','-ffree-form','-ffree-line-length-none','mpas_native_support.F90','mpas_tracer_advection_std.F','mpas_tracer_driver.F90','-o','kernel'],build,'legacy-build',timeout=240)
    if not stat.S_ISREG((build/'kernel').lstat().st_mode):raise ValueError('legacy_build_artifact')
    reports=[]
    for index,case in enumerate(cases):
        arguments=[str(case[k]) for k in ['n_cells','n_vert_levels','n_tracers','repetitions','horizontal_order','vertical_order','seed']]+['1' if case['explicit_options'] else '0']
        expected=reference.expected_output(case);previous=None;samples=[]
        for repeat in range(3):
            values=[]
            for role in ['primary','replay']:
                label=f'legacy-{index}-{repeat}-{role}';cwd=work/label;cwd.mkdir();shutil.copyfile(build/'kernel',cwd/'kernel');(cwd/'kernel').chmod(0o555)
                elapsed=app.run(['./kernel',*arguments],cwd,label,timeout=300)
                stdout=(work/'diagnostics'/(label+'.stdout')).read_bytes();stderr=(work/'diagnostics'/(label+'.stderr')).read_bytes()
                if stderr or len(stdout)>4096 or len(stdout.splitlines())!=1:raise ValueError('legacy_native_output_invalid')
                output=tuple(map(float,stdout.split()))
                if len(output)!=3 or not all(map(math.isfinite,output)) or not reference.close_output(output,expected):raise ValueError('legacy_original_numeric_gate')
                values.append(output);samples.append(elapsed)
                shutil.rmtree(cwd)
            if values[0]!=values[1] or (previous is not None and values[0]!=previous):raise ValueError('legacy_original_replay_gate')
            previous=values[0]
        reports.append(dict(case=index,correct=True,exact_replay=True,measurement_repeats=3,candidate_primary_invocations=3,candidate_replay_invocations=3,original_arguments=arguments,samples=samples))
    return dict(correct=True,case_count=len(cases),original_private_cases=8 if private else 0,supplementary_private_cases=8 if private else 0,public_cases=0 if private else 8,relative_tolerance=2e-9,absolute_tolerance=2e-10,case_timeout_seconds=300,all_original_scales_seeds_repetitions_preserved=True,cases=reports)
