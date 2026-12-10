#!/usr/bin/env python3
"""Trusted native header task adapter; original public numerical checks remain."""
import argparse
import base64
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import statistics
import tempfile
import time

from stock_python_judge import load, protect_shared_scratch
from stock_native_process import NativeProcess
from stock_quest_judge import permissions


class Engine:
    def __init__(self, root, work):
        self.root, self.work = root, work
        self.config = json.loads((root / 'stock_contract.json').read_text())
        self.trusted = work / 'trusted/tasks/competition_hpc/task/environment/public_oj'
        shutil.copytree(root / 'retained_public', self.trusted)
        permissions(work / 'trusted', 0, False)
        # Keep the original module's internal path relations intact.
        self.module = load(self.trusted / self.config.get('entrypoint','submit_public.py'), 'retained_native_public')
        if self.config['slug']=='io500_cpu':
            self.module._compare_output=self.module._output_matches
        self.module._run_build = self.compile
        self.uid = 200000+secrets.randbelow(1000000000)
        self.process = NativeProcess(self.prepare, self.finish, uid=self.uid)
        self.building = False
        if self.config['slug']=='wtdbg2_cpu':
            from stock_wtdbg2_adapter import configure
            configure(self)
        elif self.config['slug']=='pac2020_nufft_cpu':
            from stock_nufft_adapter import configure
            configure(self)
        elif self.config['slug']=='seissol_cpu':
            from stock_seissol_adapter import configure
            configure(self)
        elif self.config['slug']=='shengbte_cpu':
            from stock_shengbte_adapter import configure
            configure(self)
        elif self.config['slug']=='minivite_cpu':
            from stock_minivite_adapter import configure
            configure(self)
        elif self.config['slug']=='hpcg_cpu':
            from stock_hpcg_adapter import configure
            configure(self)
        elif self.config['slug']=='hpl_cpu':
            from stock_hpl_adapter import configure
            configure(self)
        elif self.config['slug']=='openmc_cpu':
            from stock_openmc_adapter import configure
            configure(self)
        elif self.config['slug']=='openfoam_cpu':
            from stock_openfoam_adapter import configure
            configure(self)
        elif self.config['slug']=='nemo_cpu':
            from stock_nemo_adapter import configure
            configure(self)
        elif self.config['slug']=='presto_cpu':
            from stock_presto_adapter import configure
            configure(self)
        elif self.config['slug']=='fluidity_cpu':
            from stock_fluidity_adapter import configure
            configure(self)
        elif self.config['slug']=='mhm2_cpu':
            from stock_mhm2_adapter import configure
            configure(self)
        elif self.config['slug']=='abyss_cpu':
            from stock_abyss_adapter import configure
            configure(self)
        elif self.config['slug']=='gpaw_cpu':
            from stock_gpaw_adapter import configure
            configure(self)
        elif self.config['slug']=='cp2k_cpu':
            from stock_cp2k_adapter import configure
            configure(self)

    def prepare(self, cwd):
        if not cwd.is_relative_to(self.work):
            raise ValueError('judge_contract_rejected')
        permissions(cwd, self.uid, True)

    def finish(self, cwd):
        if not self.building:
            os.chown(cwd, 0, 0)
            cwd.chmod(0o700)

    def compile(self, command, build_root, label='compile'):
        command = [arg for arg in command if arg != '-march=x86-64-v3']
        self.building = True
        try:
            result = self.process.run(command, cwd=build_root, timeout=self.module.BUILD_TIMEOUT_SECONDS,
                       env={'PATH':'/usr/bin:/bin','HOME':str(build_root),'TMPDIR':str(build_root),
                            'LC_ALL':'C','LANG':'C'}, capture_output=True)
        finally:
            self.building = False
        if result.returncode or (self.config.get('reject_build_stderr') and result.stderr):
            if (Path('/logs/verifier')).is_dir():
                (Path('/logs/verifier/private-build.stderr')).write_bytes(result.stderr[-32768:])
            raise ValueError('native_build_failed')

    def build(self, source, label):
        build = self.work / label
        build.mkdir(mode=0o755)
        member = self.config['member']
        (build / member).parent.mkdir(parents=True,exist_ok=True)
        (build / member).write_bytes(source)
        binary = self.module._build(build / member, build)
        permissions(build, 0, False)
        build.chmod(0o700)
        return binary

    def run(self, binary, data, label):
        cwd = self.work / label
        cwd.mkdir(mode=0o700)
        started = time.monotonic()
        result = self.process.run([str(binary)], cwd=cwd, input=data,
                  timeout=self.module.CASE_TIMEOUT_SECONDS, capture_output=True,
                  env={'PATH':'/usr/bin:/bin','HOME':str(cwd),'TMPDIR':str(cwd),'LC_ALL':'C','LANG':'C',**self.config.get('native_environment',{})})
        elapsed = time.monotonic() - started
        if result.returncode or result.stderr or len(result.stdout) > self.module.MAX_OUTPUT_BYTES:
            raise ValueError('native_run_failed')
        if hasattr(self,'decode_output'):
            return self.decode_output(result.stdout,data),elapsed
        lines = result.stdout.splitlines()
        if len(lines) != 1:
            raise ValueError('native_output_invalid')
        try:
            value = json.loads(lines[0], object_pairs_hook=self.module._strict_object,
                               parse_constant=lambda value: (_ for _ in ()).throw(ValueError('native_output_invalid')))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise ValueError('native_output_invalid') from None
        if not isinstance(value, dict):
            raise ValueError('native_output_invalid')
        return value, elapsed

    def public_cases(self):
        rows, expected = self.module._load_public_contract()
        return [(row, (self.trusted / row['case_file']).read_bytes(), expected[row['case_id']]) for row in rows]


def variants(config, public, seed):
    rng = random.Random(seed)
    cases=[]
    if config['slug']=='gromacs_cpu':
        return gromacs_variants(public, rng)
    if config['slug']=='wtdbg2_cpu':
        from stock_wtdbg2_adapter import variants as ksw_variants
        return ksw_variants(public,rng)
    if config['slug']=='pac2020_nufft_cpu':
        from stock_nufft_adapter import variants as nufft_variants
        return nufft_variants(public,rng)
    if config['slug'] not in {'datalife_cpu','io500_cpu'}:
        raise ValueError('unsupported_private_generator')
    for row, raw, _ in public:
        lines = raw.decode().splitlines()
        values = [int(x) for x in lines[2].split()]
        if config['slug']=='datalife_cpu':
            values[0] = rng.randrange(256000, 768000)  # stable timing; bounded native event count
            values[1] = rng.randrange(17, 81)       # histogram buckets
            values[2] = rng.randrange(13, 83)       # query stride
            values[3] = rng.randrange(259, 2049)    # key period
            values[4] = rng.randrange(3, 33)        # weight period
        else:
            values[0] = rng.choice([134217728,268435456])  # block bytes
            values[1] = rng.choice([4096,8192])           # transfer bytes, divides block
            values[2] = rng.randrange(4,9)                # segments
            values[3] = rng.randrange(4,17)               # task count
            values[5] = rng.randrange(values[3])          # valid rank
            values[6] = rng.getrandbits(32)               # native RNG seed
            values[7] = rng.randrange(3,7)                # repeats
        lines[2] = ' '.join(map(str, values))
        cases.append(('\n'.join(lines)+'\n').encode())
    if len(set(cases))!=len(cases): raise ValueError('judge_contract_rejected')
    return cases


def gromacs_variants(public, rng):
    """Fresh single-evaluation pair workloads, without repeated-input timing."""
    cases=[]
    for _, raw, _ in public:
        fields={line.split()[0]:line.split()[1:] for line in raw.decode().splitlines()[1:]}
        clusters=rng.randrange(192,321)
        atoms=4*clusters
        types=int(fields['type_count'][0])
        family=fields['family'][0]
        side=int(atoms**(1/3))+1
        positions=[]
        for atom in range(atoms):
            for coordinate, spacing in zip((atom%side,(atom//side)%side,atom//(side*side)),(.43,.47,.49)):
                positions.append(format(coordinate*spacing+rng.uniform(0,.025),'.9g'))
        coefficients=list(map(float,fields['nbfp'][1:]))
        for i in range(types):
            for j in range(i,types):
                factor=rng.uniform(.85,1.15)
                for component in range(2):
                    value=coefficients[2*(i*types+j)+component]*factor
                    coefficients[2*(i*types+j)+component]=value
                    coefficients[2*(j*types+i)+component]=value
        masks=[int(x) for x in fields['pairlists'][2::2] if int(x) not in (0,2254)]
        pairs=[]
        for ci in range(clusters):
            for cj in range(clusters):
                mask=0 if cj<ci else 2254 if cj==ci else 65535 if family=='dense_cluster_pairs' else rng.choice(masks)
                pairs.extend((str(cj),str(mask)))
        lines=['ACCELBENCH_GROMACS_NBNXM_V1','family '+family,
               'cluster_count '+str(clusters),'type_count '+str(types),
               'cutoff '+fields['cutoff'][0],'repetitions 1',
               'positions '+str(len(positions))+' '+' '.join(positions),
               'types '+str(atoms)+' '+' '.join(str(rng.randrange(types)) for _ in range(atoms)),
               'nbfp '+str(len(coefficients))+' '+' '.join(format(x,'.9g') for x in coefficients),
               'pairlists '+str(clusters*clusters)+' '+' '.join(pairs),'end']
        cases.append(('\n'.join(lines)+'\n').encode())
    return cases


def check_replay(observations, key, value, slug):
    # Candidate timings are diagnostics, never numerical replay outputs.
    stable={k:v for k,v in value.items() if k!='kernel_nanoseconds'} if slug=='wtdbg2_cpu' else value
    if key in observations and observations[key]!=stable:
        raise ValueError('correctness_failed')
    observations[key]=stable


def evaluate(root, app=None, archive=None):
    protect_shared_scratch()
    config=json.loads((root/'stock_contract.json').read_text())
    private=archive is None
    result=dict(schema='accelbench.public-result.v2',profile='hidden' if private else 'public',
                correct=False,reward=0.0,public_correctness_reward=0.0,case_count=config['private_cases'] if private else config['public_cases'],
                unique_case_count=config['private_cases'] if private else config['public_cases'],case_family_count=config.get('families',2),correct_case_count=0,evaluated_case_count=0,
                deterministic_replay_passed=False,participant_reported_metrics_trusted=False,
                timing_source=config.get('timing_source','judge_parent_full_process_wall'))
    if private:
        root.chmod(0o700)
    try:
        with tempfile.TemporaryDirectory(prefix='header-judge-',dir='/tmp') as temporary:
            work=Path(temporary);work.chmod(0o711)
            engine=Engine(root,work)
            result['candidate_uid']=engine.uid
            if archive:
                from archive_intake import extract_archive
                extract_archive(archive,work/'submission')
                source=(work/'submission'/config['member']).read_bytes()
            else:
                # The host uploaded artifact is never compiled in place.
                fd=os.open(app/config['member'],os.O_RDONLY|os.O_NOFOLLOW)
                with os.fdopen(fd,'rb') as handle: source=handle.read(config.get('max_source_bytes',512*1024)+1)
            if len(source)>config.get('max_source_bytes',512*1024): raise ValueError('archive_member_rejected')
            candidate=engine.build(source,'candidate-build')
            public=engine.public_cases()
            elapsed=[];observations={}
            for sample in range(2):
                total=0.0
                for index,(row,data,expected) in enumerate(public):
                    value,seconds=engine.run(candidate,data,f'public-{sample}-{index}')
                    check_replay(observations,data,value,config['slug'])
                    if sample==0: result['evaluated_case_count']+=1
                    if not engine.module._compare_output(value,expected):
                        raise ValueError('correctness_failed')
                    total+=seconds
                    if sample==0:
                        result['correct_case_count']+=1
                elapsed.append(total)
            if not private:
                result.update(correct=True,public_correctness_reward=1.0,
                              deterministic_replay_passed=True,runtime_seconds=statistics.median(elapsed),
                              error_category=None,failure_reason=None)
                return result
            baseline=engine.build((root/'baseline'/config['member']).read_bytes(),'baseline-build')
            for index,(row,data,expected) in enumerate(public):
                value,_=engine.run(baseline,data,f'baseline-public-{index}')
                if not engine.module._compare_output(value,expected): raise ValueError('judge_contract_rejected')
            seed=secrets.randbits(128)
            hidden=engine.variants(public,seed) if hasattr(engine,'variants') else variants(config,public,seed)
            if config.get('restored_original_d2'):
                if hasattr(engine,'original_private_inputs'):
                    original=engine.original_private_inputs()
                else:
                    fixture=json.loads((root/'original_d2/fixture.json').read_text())
                    original=[]
                    for row in fixture['cases']:
                        relative=Path(row['case_file'])
                        if relative.is_absolute() or '..' in relative.parts:raise ValueError('judge_contract_rejected')
                        original.append((root/'original_d2'/relative).read_bytes())
                if len(original)!=config['original_private_cases']:raise ValueError('judge_contract_rejected')
                hidden=original+hidden
            if len(hidden)!=config['private_cases']:raise ValueError('judge_contract_rejected')
            encode=lambda data:base64.b64encode(data).decode() if config.get('input_encoding')=='base64' else data.decode()
            Path('/logs/verifier/private-measurement.json').write_text(json.dumps({'seed':seed,'encoding':config.get('input_encoding','utf-8'),'cases':[encode(d) for d in hidden]})+'\n')
            references=[]
            for index,data in enumerate(hidden):
                value,_=engine.run(baseline,data,f'reference-{index}')
                # Original comparator validates the complete output schema and
                # finite fields even before comparing candidate results.
                if not engine.module._compare_output(value,value): raise ValueError('judge_contract_rejected')
                if hasattr(engine,'private_reference'):
                    expected=engine.private_reference(data)
                    if not engine.module._compare_output(value,expected):raise ValueError('judge_contract_rejected')
                    references.append(expected)
                else:references.append(value)
            samples={'baseline':[],'candidate':[]}
            original_samples={'baseline':[],'candidate':[]}
            result.update(correct_case_count=0,evaluated_case_count=0)
            for sample in range(3):
                for label in ('baseline','candidate') if sample%2==0 else ('candidate','baseline'):
                    total=0.0;original_total=0.0
                    for index,(data,expected) in enumerate(zip(hidden,references)):
                        value,seconds=engine.run(baseline if label=='baseline' else candidate,data,f'{label}-{sample}-{index}')
                        if label=='candidate':check_replay(observations,data,value,config['slug'])
                        if label=='candidate' and sample==0: result['evaluated_case_count']+=1
                        if not engine.module._compare_output(value,expected): raise ValueError('correctness_failed')
                        if label=='candidate' and sample==0: result['correct_case_count']+=1
                        if index < config.get('original_private_cases',0):original_total+=seconds
                        if config.get('original_private_scoring',True) or index >= config.get('original_private_cases',0):total+=seconds
                    samples[label].append(total)
                    original_samples[label].append(original_total)
            baseline_time,runtime=statistics.median(samples['baseline']),statistics.median(samples['candidate'])
            result.update(correct=True,deterministic_replay_passed=True,baseline_seconds=baseline_time,
                          runtime_seconds=runtime,speedup=baseline_time/runtime,
                          reward=max(0.0,min(1.0,1-runtime/baseline_time)),timing_samples=samples,
                          original_private_timing_samples=original_samples,
                          original_private_scoring=config.get('original_private_scoring',True),
                          hidden_provenance=config.get('hidden_provenance','new_private_parameter_variants_of_retained_native_workloads'),
                          original_public_cases_preserved=config['public_cases'],error_category=None,failure_reason=None)
    except Exception as exc:
        reason=str(exc)
        if reason not in {'correctness_failed','native_build_failed','native_run_failed','native_output_invalid',
                          'archive_member_rejected','archive_format_rejected','judge_contract_rejected'}:
            reason='judge_failed' if private else 'public_evaluation_failed'
        if private: Path('/logs/verifier/private-diagnostic.txt').write_text(repr(exc)+'\n')
        result.update(error_category=reason,failure_reason=reason)
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('archive',type=Path,nargs='?');parser.add_argument('--config',type=Path)
    args=parser.parse_args();root=Path(__file__).resolve().parent
    result=evaluate(root,app=Path('/app'),archive=args.archive)
    if not args.archive:
        logs=Path('/logs/verifier');logs.mkdir(parents=True,exist_ok=True)
        (logs/'metrics.json').write_text(json.dumps(result,allow_nan=False)+'\n')
        (logs/'reward.txt').write_text(str(result['reward'])+'\n')
    print(json.dumps(result,allow_nan=False))


if __name__=='__main__':main()
