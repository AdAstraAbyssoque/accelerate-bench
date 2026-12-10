"""Original ylmr2 workloads, independent Legendre oracle and unchanged gates."""
import json,math,shutil,stat,statistics
FLAGS=['-O3','-cpp','-std=f2008','-march=x86-64-v3','-fno-math-errno','-pipe']

def parse(stdout,stderr):
    if stderr or len(stdout)>4096 or len(stdout.splitlines())!=1:raise ValueError('legacy_native_workload_execution_failed')
    fields=stdout.decode('ascii').split()
    if len(fields)!=6:raise ValueError('legacy_native_output_invalid')
    count=int(fields[0]);values=tuple(float(x) for x in fields[1:])
    if count<1 or not all(math.isfinite(x) for x in values):raise ValueError('legacy_native_output_invalid')
    return (count,*values)

def close(a,b):return a[0]==b[0] and all(math.isclose(x,y,rel_tol=5e-9,abs_tol=1e-8) for x,y in zip(a[1:],b[1:]))

def evaluate(root,source,work,private,app):
    files=['original_private_fixture.json','supplementary_private_fixture.json'] if private else ['retained_public/public_fixture.json']
    cases=[]
    for name in files:cases.extend(json.loads((root/'legacy'/name).read_text())['cases'])
    binaries={}
    for role in ['candidate','reference']:
        cwd=work/f'legacy-build-{role}';cwd.mkdir()
        for name in ['upf_support.f90','qe_ylmr2_driver.f90']:shutil.copyfile(root/'legacy/vendor'/name,cwd/name)
        command=['gfortran',*FLAGS]
        if role=='reference':command+=['-DUSE_QE_REFERENCE']
        command+=['upf_support.f90','qe_ylmr2_driver.f90']
        if role=='candidate':shutil.copyfile(source/'upflib/ylmr2.f90',cwd/'ylmr2.f90');command+=['ylmr2.f90']
        app.run(command+['-o','kernel'],cwd,f'legacy-build-{role}',timeout=180)
        if not stat.S_ISREG((cwd/'kernel').lstat().st_mode):raise ValueError('legacy_build_artifact')
        binaries[role]=cwd/'kernel'
    reports=[]
    for i,case in enumerate(cases):
        arguments=[str(case[k]) for k in ['family_mode','lmax','vector_count','repetitions','seed']]
        repeats=3;previous=None;samples={'candidate':[],'reference':[]}
        for repeat in range(repeats):
            values={}
            for role in (['reference','candidate'] if repeat%2==0 else ['candidate','reference']):
                label=f'legacy-{i}-{repeat}-{role}';cwd=work/label;cwd.mkdir();shutil.copyfile(binaries[role],cwd/'kernel');(cwd/'kernel').chmod(0o555)
                samples[role].append(app.run(['./kernel',*arguments],cwd,label,timeout=300))
                values[role]=parse((work/'diagnostics'/(label+'.stdout')).read_bytes(),(work/'diagnostics'/(label+'.stderr')).read_bytes())
            # The original source-hidden evaluator runs three measurements;
            # each runner invocation has its own primary AND candidate replay.
            label=f'legacy-{i}-{repeat}-candidate-replay';cwd=work/label;cwd.mkdir();shutil.copyfile(binaries['candidate'],cwd/'kernel');(cwd/'kernel').chmod(0o555)
            app.run(['./kernel',*arguments],cwd,label,timeout=300)
            replay=parse((work/'diagnostics'/(label+'.stdout')).read_bytes(),(work/'diagnostics'/(label+'.stderr')).read_bytes())
            if replay!=values['candidate']:raise ValueError('legacy_original_nested_replay_gate')
            if not close(values['candidate'],values['reference']):raise ValueError('legacy_original_numeric_gate')
            if previous is not None and values['candidate']!=previous:raise ValueError('legacy_original_replay_gate')
            previous=values['candidate']
        reports.append(dict(case=i,correct=True,exact_replay=True,measurement_repeats=repeats,candidate_primary_invocations=repeats,candidate_replay_invocations=repeats,reference_invocations=repeats,original_arguments=arguments,samples=samples))
    return dict(correct=True,case_count=len(cases),original_private_cases=8 if private else 0,supplementary_private_cases=8 if private else 0,public_cases=0 if private else 8,relative_tolerance=5e-9,absolute_tolerance=1e-8,case_timeout_seconds=300,all_original_scales_seeds_repetitions_preserved=True,cases=reports)
