"""Retain every original Fluidity functional_2d public/private workload."""
from pathlib import Path
import json,math,shutil
FLAGS=['-O3','-std=gnu++17','-march=haswell','-fno-math-errno','-pipe','-DUSING_DOUBLE_PRECISION']
EDITABLE=Path('libadaptivity/load_balance/src/functional_2d.cpp')
FIELDS=('family_mode','operation','triangle_count','repetitions','seed')


def load(path,profile):
    payload=json.loads(path.read_text());cases=payload.get('cases')
    if payload.get('profile')!=profile or not isinstance(cases,list) or len(cases)!=8:raise ValueError('legacy_fixture_invalid')
    rows=[]
    for case in cases:
        if set(case)!={'case_id','family',*FIELDS}:raise ValueError('legacy_fixture_invalid')
        if case['family'] not in {'isotropic_metric_triangles','anisotropic_degenerate_triangles'}:raise ValueError('legacy_fixture_invalid')
        if any(type(case[x]) is not int for x in FIELDS):raise ValueError('legacy_fixture_invalid')
        rows.append(case)
    return rows


def parse(data):
    fields=data.decode('ascii').split()
    if len(fields)!=6:raise ValueError('legacy_output_invalid')
    count=int(fields[0]);values=tuple(float(x) for x in fields[1:])
    if count<1 or any(not math.isfinite(x) for x in values):raise ValueError('legacy_output_invalid')
    return count,values


def close(actual,expected):
    return actual[0]==expected[0] and all(math.isclose(a,b,rel_tol=5e-10,abs_tol=1e-9) for a,b in zip(actual[1],expected[1]))


def evaluate(root,app,source,private):
    work=app.work/'legacy';work.mkdir(mode=0o711);include=work/'include';include.mkdir();kernel=work/'kernel';kernel.mkdir()
    for name in ('confdefs.h','functional_2d.h','samtypes.h'):shutil.copyfile(root/'legacy'/name,include/name)
    shutil.copyfile(root/'legacy/fluidity_functional_driver.cpp',work/'driver.cpp')
    shutil.copyfile(source/EDITABLE,kernel/EDITABLE.name)
    candidate=work/'candidate';reference=work/'reference'
    app.run(['g++',*FLAGS,'-I',include,work/'driver.cpp',kernel/EDITABLE.name,'-o',candidate],work,'legacy-build-candidate',timeout=300)
    app.run(['g++',*FLAGS,'-DUSE_FLUIDITY_REFERENCE','-I',include,work/'driver.cpp','-o',reference],work,'legacy-build-reference',timeout=300)
    from native_permissions import permissions
    permissions(work,0,False);work.chmod(0o711);runs=work/'runs';runs.mkdir(mode=0o711)
    def execute(binary,case,label,timed=False):
        cwd=runs/label;cwd.mkdir(mode=0o700)
        return app.capture([binary,*(str(case[x]) for x in FIELDS)],cwd,label,timeout=300,timed=timed)
    reports=[]
    for profile in (['public','private'] if private else ['public']):
        for index,case in enumerate(load(root/f'legacy/{profile}_fixture.json',profile)):
            expected=parse(execute(reference,case,f'legacy-{profile}-{index}-reference'));previous=None;samples=[]
            for repeat in range(2):
                data,seconds=execute(candidate,case,f'legacy-{profile}-{index}-candidate-{repeat}',timed=True);observed=parse(data)
                if not close(observed,expected) or (previous is not None and observed!=previous):raise ValueError('legacy_numerical_or_replay_mismatch')
                previous=observed;samples.append(seconds)
            reports.append({'profile':profile,'case':index,'family':case['family'],'operation':case['operation'],'repetitions_preserved':case['repetitions'],'candidate_invocations':2,'correct':True,'samples':samples})
    pc=sum(x['profile']=='public' for x in reports);hc=sum(x['profile']=='private' for x in reports)
    if pc!=8 or hc!=(8 if private else 0):raise ValueError('legacy_case_count_mismatch')
    return {'correct':True,'original_public_cases_preserved':pc,'original_private_cases_preserved':hc,'candidate_invocations':2*len(reports),'inner_repetitions':sum(x['repetitions_preserved']*2 for x in reports),'deterministic_replay_passed':True,'identity_hash_gates_used':False,'rows':reports}
