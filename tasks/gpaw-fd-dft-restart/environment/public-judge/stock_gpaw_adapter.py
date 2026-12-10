"""Retain GPAW's scalar reference, symbol boundary, and full original D2."""
import json
import random
import shutil
import time
from stock_quest_judge import permissions


def configure(engine):
    module=engine.module;native=engine.trusted/'native'
    module.PUBLIC_FIXTURE=engine.trusted/'public_fixture.json'
    module.MAX_OUTPUT_BYTES=4096
    flags=['/usr/bin/gcc',*[f for f in module.COMPILE_FLAGS if f!='-march=x86-64-v3']]
    reference_root=engine.work/'independent-reference-build';reference_root.mkdir()
    support=reference_root/'source/c/bmgs';support.mkdir(parents=True)
    shutil.copy2(native/'bmgs.h',support/'bmgs.h');shutil.copy2(native/'extensions.h',support.parent/'extensions.h')
    reference=reference_root/'reference';casegen=reference_root/'casegen'
    driver=native/'gpaw_fd_driver.c'
    engine.compile(flags+['-I',str(support),'-DUSE_GPAW_REFERENCE',str(driver),'-lm','-static','-o',str(reference)],reference_root)
    engine.compile(flags+[str(native/'gpaw_fd_casegen.c'),'-lm','-o',str(casegen)],reference_root)
    permissions(reference_root,0,False)
    counter=0
    def fresh(label):
        nonlocal counter
        counter+=1;root=engine.work/(label+'-'+str(counter));root.mkdir(mode=0o700);return root
    def process(command,root):
        return engine.process.run(command,cwd=root,timeout=module.CASE_TIMEOUT_SECONDS,capture_output=True,
            env={'PATH':'/usr/bin:/bin','HOME':str(root),'TMPDIR':str(root),'LC_ALL':'C','LANG':'C',
                 'OMP_NUM_THREADS':'1','OMP_DYNAMIC':'FALSE'})
    def generate(case):
        root=fresh('generate');path=root/'input.bin'
        args=[str(casegen),str(path),'0' if case['operator']=='laplace' else '1',str(case['order']),
              str(case['direction']),*map(str,case['dimensions']),*map(repr,case['spacing']),
              repr(case['scale']),str(case['repetitions']),str(case['seed'])]
        result=process(args,root)
        if result.returncode or result.stdout or result.stderr or not path.is_file() or path.is_symlink():raise ValueError('judge_contract_rejected')
        data=path.read_bytes();path.unlink()
        if not 0<len(data)<=module.MAX_PAYLOAD_BYTES:raise ValueError('judge_contract_rejected')
        return data
    def run(binary,data,label):
        root=fresh(label);path=root/'input.bin';path.write_bytes(data)
        started=time.monotonic();result=process([str(binary),str(path)],root);elapsed=time.monotonic()-started
        if result.returncode:raise ValueError('native_run_failed')
        if path.exists():raise ValueError('native_output_invalid')
        try:value=module._parse_output(result.stdout,result.stderr,result.returncode)
        except Exception:raise ValueError('native_output_invalid') from None
        return value,elapsed
    def build(source,root):
        include=root/'c/bmgs';shutil.copy2(native/'bmgs.h',include/'bmgs.h');shutil.copy2(native/'extensions.h',include.parent/'extensions.h')
        obj=root/'participant.o';binary=root/'participant'
        engine.compile(flags+['-I',str(include),'-c',str(source),'-o',str(obj)],root)
        result=process(['/usr/bin/nm','--format=posix','-g','--defined-only',str(obj)],root)
        names={line.split()[0] for line in result.stdout.decode('ascii').splitlines() if line.split()}
        if result.returncode or names!={'bmgs_fd'}:raise ValueError('native_build_failed')
        engine.compile(flags+['-I',str(include),str(driver),str(obj),'-lm','-static','-o',str(binary)],root)
        result=process(['/usr/bin/readelf','--program-headers',str(binary)],root)
        if result.returncode or b'INTERP' in result.stdout:raise ValueError('native_build_failed')
        return binary
    def expected(data):return run(reference,data,'independent-reference')[0]
    def public_cases():
        cases,_=module._load_public_cases();rows=[]
        for case in cases:
            data=generate(case);rows.append((case,data,expected(data)))
        return rows
    def original_inputs():
        rows=json.loads((engine.root/'original_d2/fixture.json').read_text())['cases']
        if len(rows)!=8 or {r['family'] for r in rows}!=module.FAMILIES:raise ValueError('judge_contract_rejected')
        return [generate(row) for row in rows]
    def variants(public,seed):
        rng=random.Random(seed)
        return [generate(dict(row,seed=rng.randrange(1,2**63),dimensions=[rng.randrange(70,103) for _ in range(3)],
                              repetitions=1,scale=rng.uniform(.35,1.65))) for row,_,_ in public]
    module._build=build;module._compare_output=module._close
    engine.run=run;engine.public_cases=public_cases;engine.private_reference=expected
    engine.original_private_inputs=original_inputs;engine.variants=variants
