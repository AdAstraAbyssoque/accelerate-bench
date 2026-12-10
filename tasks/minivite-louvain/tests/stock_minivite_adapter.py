"""Retained miniVite community-selection semantics and independent reference."""
import random
import json
from stock_python_judge import load


def configure(engine):
    module=engine.module;module.PUBLIC_FIXTURE=engine.trusted/'public_fixture.json'
    generator=load(engine.trusted/'generate_fixture.py','minivite_generator')
    reference=load(engine.trusted/'native_reference.py','minivite_reference')
    module.BUILD_TIMEOUT_SECONDS=90;module.CASE_TIMEOUT_SECONDS=300;module.MAX_OUTPUT_BYTES=4096
    expected_inputs={}
    def prepare(case):
        data=reference.request_text(case).encode()
        expected=reference.expected(case)
        expected={key:expected[key] for key in ('digest','repetitions')}
        expected_inputs[data]=expected
        return data,expected
    def build(source,root):
        binary=root/'minivite_runner'
        engine.compile(['/usr/bin/g++','-O3','-std=c++17','-fopenmp','-I',str(engine.trusted),
                        '-I',str(root),str(engine.trusted/'minivite_kernel_runner.cpp'),'-o',str(binary)],root)
        return binary
    keys=('case_id','family','seed','local_count','remote_count','candidate_count','repetitions','scenario')
    def public_cases():
        rows=[]
        for row in module._public_cases():
            data,expected=prepare(generator.generate_case({key:row[key] for key in keys}))
            rows.append((row,data,expected))
        return rows
    def variants(public,seed):
        rng=random.Random(seed);result=[]
        for row,_,_ in public:
            for attempt in range(32):
                local=rng.randrange(48,97)
                remote=0 if row['family']=='local_community_moves' else rng.randrange(48,129)
                spec=dict(case_id='private_'+str(len(result)),family=row['family'],scenario=row['scenario'],
                          seed=rng.getrandbits(63),local_count=local,remote_count=remote,
                          candidate_count=rng.randrange(24,min(local+remote,80)+1),repetitions=rng.randrange(25001,40002))
                try:case=generator.generate_case(spec)
                except ValueError as exc:
                    if str(exc)!='fixture_selection_diversity_invalid':raise
                    continue
                data,_=prepare(case);result.append(data);break
            else:raise ValueError('judge_contract_rejected')
        return result
    def compare(actual,expected):
        return (isinstance(actual,dict) and set(actual)=={'digest','repetitions'}
                and type(actual['repetitions']) is int and actual['repetitions']>0
                and isinstance(actual['digest'],str) and len(actual['digest'])==16
                and all(c in '0123456789abcdef' for c in actual['digest']) and actual==expected)
    def originals():
        rows=json.loads((engine.root/'original_d2/fixture.json').read_text())['cases']
        goldens=json.loads((engine.root/'original_d2/golden.json').read_text())['cases']
        assert len(rows)==8 and set(goldens)=={r['case_id'] for r in rows}
        result=[]
        for row in rows:
            case=generator.generate_case({key:row[key] for key in keys})
            if case['case_digest']!=row['case_digest']:raise ValueError('judge_contract_rejected')
            data=reference.request_text(case).encode();target=goldens[row['case_id']]
            assert set(target)=={'digest','repetitions'} and target['repetitions']==row['repetitions']
            expected_inputs[data]=target;result.append(data)
        return result
    engine.original_private_inputs=originals
    module._build=build;module._compare_output=compare
    engine.public_cases=public_cases;engine.private_reference=lambda data:expected_inputs[data];engine.variants=variants
