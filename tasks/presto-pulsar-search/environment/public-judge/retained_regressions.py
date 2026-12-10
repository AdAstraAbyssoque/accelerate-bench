"""Original response-bank workloads and independent sinc reference, intact."""
import importlib.util,json,shutil

def evaluate(root,app,source,reference,private):
    spec=importlib.util.spec_from_file_location('presto_original_run',root/'run_runtime.py');old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    builds={}
    for role in ['candidate','reference']:
        directory=app.work/('legacy-build-'+role);directory.mkdir()
        for name in ['presto_response_driver.c','presto_support.c','presto.h']:shutil.copyfile(root/name,directory/name)
        if role=='candidate':shutil.copyfile(source/'src/responses.c',directory/'responses.c')
        cmd=['gcc','-O3','-std=gnu11','-march=x86-64-v3','-fno-math-errno','-ffunction-sections','-fdata-sections','-pipe','-I.','presto_support.c','presto_response_driver.c']
        cmd+=['responses.c'] if role=='candidate' else ['-DUSE_PRESTO_REFERENCE']
        cmd+=['-Wl,--gc-sections','-lm','-o','runner'];app.run(cmd,directory,'legacy-build-'+role,timeout=180)
        from stock_quest_judge import permissions
        permissions(directory,0,False);directory.chmod(0o700);builds[role]=directory
    records=[]
    for profile in ['public']+(['private'] if private else []):
        cases=json.loads((root/(profile+'_fixture.json')).read_text())['cases']
        if len(cases)!=8:raise ValueError('legacy_case_count')
        for i,c in enumerate(cases):
            previous=None
            for trial in range(3 if profile=='private' else 1):
                pair={}
                for role in ['reference','candidate','candidate-replay']:
                    tree=builds['reference' if role=='reference' else 'candidate'];label=f'legacy-{profile}-{i}-{trial}-{role}'
                    path=app.work/label;path.mkdir();app.run([tree/'runner',*old._arguments(c)],path,label,tree,timeout=300)
                    logs=app.work/'diagnostics';out=old._parse_output((logs/(label+'.stdout')).read_bytes(),(logs/(label+'.stderr')).read_bytes(),0);pair[role]=out;shutil.rmtree(path)
                if not old._close(pair['candidate'],pair['reference']) or pair['candidate']!=pair['candidate-replay'] or (previous is not None and previous!=pair['candidate']):raise ValueError('legacy_numerical_or_replay_mismatch')
                previous=pair['candidate']
            records.append(dict(profile=profile,index=i,correct=True,rounds=3 if profile=='private' else 1,executions_per_round=2,offset_count=c['offset_count'],numkern=c['numkern'],numbetween=c['numbetween']))
    return dict(correct=True,public_cases=8,private_cases=8 if private else 0,original_test_semantics_preserved=True,records=records)
