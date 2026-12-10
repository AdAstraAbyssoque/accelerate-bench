"""Retained ShengBTE Fortran ABI, independent equations and numerical checks."""
import random
import shutil
import json
import time
from stock_quest_judge import permissions


def configure(engine):
    module=engine.module;module.FIXTURE=engine.trusted/'public_fixture.json'
    native=engine.trusted/'native'
    flags=['/usr/bin/gfortran','-O3','-fopenmp','-cpp','-ffree-line-length-none','-fno-fast-math','-pipe']
    reference_root=engine.work/'independent-reference-build';reference_root.mkdir()
    reference=reference_root/'reference'
    module_source=native/'shengbte_host_modules.f90'
    driver=native/'shengbte_conductivity_driver.F90'
    engine.compile(flags+['-DUSE_SHENGBTE_REFERENCE',str(module_source),str(native/'reference_conductivity.f90'),str(driver),'-o',str(reference)],reference_root)
    permissions(reference_root,0,False)
    reference_root.chmod(0o700)
    (engine.work/'trusted').chmod(0o700)
    counter=0
    def fresh(label):
        nonlocal counter
        counter+=1;root=engine.work/(label+'-'+str(counter));root.mkdir(mode=0o700)
        return root
    def generate(case):
        root=fresh('input-generation');path=root/'input.bin'
        module._write_input(path,case)
        return path.read_bytes()
    def run(binary,data,label):
        root=fresh(label);path=root/'input.bin';path.write_bytes(data)
        started=time.monotonic()
        staged=root/'runner';shutil.copyfile(binary,staged);staged.chmod(0o555)
        result=engine.process.run([str(staged),str(path)],cwd=root,timeout=module.CASE_TIMEOUT_SECONDS,capture_output=True,
                env={'PATH':'/usr/bin:/bin','HOME':str(root),'TMPDIR':str(root),'LC_ALL':'C','LANG':'C',
                     'OMP_NUM_THREADS':'1','OMP_DYNAMIC':'FALSE','OPENBLAS_NUM_THREADS':'1'})
        elapsed=time.monotonic()-started
        if result.returncode:raise ValueError('native_run_failed')
        if path.exists() or path.is_symlink():raise ValueError('native_output_invalid')
        return module._parse_output(result.stdout,result.stderr),elapsed
    def build(source,root):
        binary=root/'participant'
        local_module=root/'host_modules.f90';shutil.copyfile(module_source,local_module)
        local_driver=root/'driver.F90';shutil.copyfile(driver,local_driver)
        engine.compile(flags+[str(local_module),str(source),str(local_driver),'-o',str(binary)],root)
        return binary
    def expected(data):return run(reference,data,'independent-reference')[0]
    def public_cases():
        rows=[]
        for case in module._load_cases():
            data=generate(case);rows.append((case,data,expected(data)))
        return rows
    def variants(public,seed):
        rng=random.Random(seed)
        return [generate(dict(row,nbands=rng.randrange(6,17),nptk=rng.randrange(2000,6001),nticks=rng.randrange(32,129),
                              repetitions=1,temperature=rng.uniform(200,900),volume=rng.uniform(80,500),
                              spectrum_variant=rng.randrange(2**31),velocity_variant=rng.randrange(2**31),response_variant=rng.randrange(2**31)))
                for row,_,_ in public]
    engine.original_private_inputs=lambda: [generate(row) for row in json.loads((engine.root/"original_d2/fixture.json").read_text())["cases"]]
    module._build=build;module._compare_output=module._close
    engine.run=run;engine.public_cases=public_cases;engine.private_reference=expected;engine.variants=variants

