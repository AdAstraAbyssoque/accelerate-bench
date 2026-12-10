"""Full MHM2 private hash fixtures and independent scalar hash reference."""
import json
import random
import shutil
import time
from stock_python_judge import load
from stock_quest_judge import permissions


def configure(engine):
    module=engine.module;native=engine.trusted/'native';module.PUBLIC_FIXTURE=engine.trusted/'public_fixture.json'
    module.MAX_OUTPUT_BYTES=4096
    flags=['/usr/bin/gcc',*[f for f in module.COMPILE_FLAGS if f!='-march=x86-64-v3']]
    driver=native/'mhm2_hash_driver.c';counter=0
    def process(args,root):
        return engine.process.run(args,cwd=root,timeout=module.CASE_TIMEOUT_SECONDS,capture_output=True,
            env={'PATH':'/usr/bin:/bin','HOME':str(root),'TMPDIR':str(root),'LC_ALL':'C','LANG':'C'})
    reference_root=engine.work/'independent-reference-build';reference_root.mkdir()
    reference=reference_root/'reference'
    engine.compile(flags+['-static','-I',str(native),'-DUSE_MHM2_REFERENCE',str(driver),'-o',str(reference)],reference_root)
    permissions(reference_root,0,False)
    def build(source,root):
        shutil.copy2(native/'hash_funcs.h',source.parent/'hash_funcs.h')
        obj=root/'candidate.o';binary=root/'program'
        engine.compile(flags+['-I',str(source.parent),'-c',str(source),'-o',str(obj)],root)
        result=process(['/usr/bin/nm','--format=posix','-g','--defined-only',str(obj)],root)
        names={line.split()[0] for line in result.stdout.decode('ascii').splitlines() if line.split()}
        if result.returncode or names!=module.EXPECTED_SYMBOLS:raise ValueError('native_build_failed')
        engine.compile(flags+['-static','-I',str(source.parent),str(driver),str(obj),'-o',str(binary)],root)
        result=process(['/usr/bin/readelf','--program-headers',str(binary)],root)
        if result.returncode or b'INTERP' in result.stdout:raise ValueError('native_build_failed')
        return binary
    def run(binary,data,label):
        nonlocal counter
        counter+=1;root=engine.work/(label+'-'+str(counter));root.mkdir(mode=0o700)
        started=time.monotonic();result=process([str(binary),*module._arguments(json.loads(data))],root);elapsed=time.monotonic()-started
        if result.returncode:raise ValueError('native_run_failed')
        try:value=module._parse_output(result.stdout,result.stderr,result.returncode)
        except Exception:raise ValueError('native_output_invalid') from None
        return value,elapsed
    def expected(data):return run(reference,data,'independent-reference')[0]
    def public_cases():
        cases,_=module._load_public_cases();rows=[]
        for row in cases:
            data=json.dumps(row).encode();rows.append((row,data,expected(data)))
        return rows
    def original_rows():
        validator=load(engine.root/'original_d2/validator.py','mhm2_original_validator')
        errors=[];rows,_=validator._case_set(json.loads((engine.root/'original_d2/fixture.json').read_text()),'private',errors)
        if errors:raise ValueError('judge_contract_rejected')
        return rows
    def originals():return [json.dumps(row).encode() for row in original_rows()]
    def variants(public,seed):
        rng=random.Random(seed)
        # Preserve original private buffer/window sizes; avoid repeated windows in timing.
        return [json.dumps(dict(row,seed=rng.randrange(1,2**63),repetitions=1)).encode() for row in original_rows()]
    module._build=build;module._compare_output=lambda actual,target:actual==target
    engine.run=run;engine.public_cases=public_cases;engine.private_reference=expected
    engine.original_private_inputs=originals;engine.variants=variants
