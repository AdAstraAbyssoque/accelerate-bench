"""Retain HPL's complete private cases and independent bit-exact row swaps."""
import json
import time
from stock_quest_judge import permissions


def configure(engine):
    module=engine.module;native=engine.trusted/'vendor'
    module.PUBLIC_FIXTURE=engine.trusted/'public_fixture.json'
    module.BUILD_TIMEOUT_SECONDS=180;module.CASE_TIMEOUT_SECONDS=300;module.MAX_OUTPUT_BYTES=4096
    flags=['/usr/bin/cc',*[x for x in module.COMPILE_FLAGS if x!='-march=x86-64-v3'],'-I',str(native)]
    driver=native/'hpl_host_driver.c'
    root=engine.work/'independent-reference-build';root.mkdir()
    reference=root/'reference';materializer=root/'materializer'
    for target,macro in ((reference,'-DUSE_HPL_REFERENCE'),(materializer,'-DACCELBENCH_MATERIALIZER')):
        engine.compile(flags+[macro,str(driver),'-o',str(target)],root)
    permissions(root,0,False)
    counter=0
    def fresh(label):
        nonlocal counter
        counter+=1;root=engine.work/(label+'-'+str(counter));root.mkdir(mode=0o700)
        return root
    def process(command,root):
        return engine.process.run(command,cwd=root,timeout=module.CASE_TIMEOUT_SECONDS,capture_output=True,
                env={'PATH':'/usr/bin:/bin','HOME':str(root),'TMPDIR':str(root),'LC_ALL':'C','LANG':'C'})
    def generate(case):
        root=fresh('materialize')
        result=process([str(materializer),*module._case_arguments(case)],root)
        if result.returncode or result.stderr or not result.stdout:raise ValueError('judge_contract_rejected')
        return result.stdout
    def run(binary,data,label):
        root=fresh(label);path=root/'input.bin';path.write_bytes(data)
        started=time.monotonic()
        result=process(['/bin/bash','-c','exec "$1" < "$2"','hpl-input',str(binary),str(path)],root)
        elapsed=time.monotonic()-started
        if result.returncode or result.stderr:raise ValueError('native_run_failed')
        if len(result.stdout)>module.MAX_OUTPUT_BYTES:raise ValueError('native_output_invalid')
        output=root/'output.txt';output.write_bytes(result.stdout)
        try:value=module._parse_output(output)
        except Exception:raise ValueError('native_output_invalid') from None
        return value,elapsed
    def build(source,root):
        binary=root/'participant';engine.compile(flags+[str(driver),str(source),'-o',str(binary)],root)
        return binary
    def expected(data):return run(reference,data,'independent-reference')[0]
    def cases(path):
        validation=module.validate_fixture(path,module.PUBLIC_FIXTURE)
        if validation['errors']:raise ValueError('judge_contract_rejected')
        return json.loads(path.read_text())['cases']
    def public_cases():
        rows=[]
        for case in cases(module.PUBLIC_FIXTURE):
            data=generate(case);rows.append((case,data,expected(data)))
        return rows
    def variants(public,seed):
        return [generate(case) for case in cases(engine.root/'retained_private_fixture.json')]
    module._build=build;module._compare_output=lambda actual,expected:actual==expected
    engine.run=run;engine.public_cases=public_cases;engine.private_reference=expected;engine.variants=variants
