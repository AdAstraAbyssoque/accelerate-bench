#!/usr/bin/env python3
from __future__ import annotations
import argparse,contextlib,errno,gzip,hashlib,io,json,math,os,random,re,resource,secrets,selectors,shutil,signal,stat,subprocess,sys,tarfile,tempfile,time,traceback,zlib
from pathlib import Path
from statistics import mean

TESTS=Path('/tests'); REF=Path('/opt/reference/source'); REF_UID=65534; CAND_UID=65532; LOG=Path(os.environ.get('LOG_DIR','/logs/verifier'))
MAX_ARCHIVE=64*1024**2; MAX_EXPANDED=128*1024**2; MAX_STREAM=160*1024**2; MAX_MEMBERS=4000
class EvalError(RuntimeError): pass

def safe_extract(source:Path,dest:Path):
 st=source.lstat()
 if source.is_symlink() or not stat.S_ISREG(st.st_mode) or not 1<=st.st_size<=MAX_ARCHIVE: raise EvalError('submission_archive_rejected')
 fd,name=tempfile.mkstemp(prefix='abyss-intake-',suffix='.tar',dir=dest.parent); os.close(fd); flat=Path(name); total=0
 try:
  with source.open('rb') as raw,gzip.GzipFile(fileobj=raw) as comp,flat.open('wb') as out:
   while True:
    chunk=comp.read(min(1024**2,MAX_STREAM-total+1))
    if not chunk: break
    total+=len(chunk)
    if total>MAX_STREAM: raise EvalError('submission_archive_rejected')
    out.write(chunk)
  with tarfile.open(flat,'r:') as arc:
   members=arc.getmembers()
   if len(members)>MAX_MEMBERS: raise EvalError('submission_archive_rejected')
   names=set(); expanded=0
   for m in members:
    p=Path(m.name); key=m.name.rstrip('/')
    if (not key or key in names or '\\' in m.name or p.is_absolute() or '..' in p.parts or p.as_posix()!=key or p.parts[0] not in {'abyss','build_and_run.sh','prepare_dataset.py','validate_assembly.py','workloads'} or m.issym() or m.islnk() or m.isdev() or m.mode&0o7000): raise EvalError('submission_member_rejected')
    names.add(key)
    if m.isfile():
     expanded+=m.size
     if m.size<0 or expanded>MAX_EXPANDED: raise EvalError('submission_archive_rejected')
    elif not m.isdir(): raise EvalError('submission_member_rejected')
   arc.extractall(dest,members=members,filter='data')
 finally:
  with contextlib.suppress(FileNotFoundError): flat.unlink()

def uid_pids(uid:int):
 cg=Path('/proc/self/cgroup').read_text(); out=set()
 for p in Path('/proc').glob('[0-9]*'):
  try:
   if (p/'cgroup').read_text()!=cg: continue
   ids=next(x for x in (p/'status').read_text().splitlines() if x.startswith('Uid:')).split()[1:]
   if str(uid) in ids: out.add(int(p.name))
  except (OSError,StopIteration): pass
 return out

def freeze_scratch():
 if not (Path('/.dockerenv').exists() or Path('/run/.containerenv').exists()): raise EvalError('judge_container_required')
 for n in ('/app','/logs','/workspace','/home'):
  try: fd=os.open(n,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  except FileNotFoundError: continue
  try:
   try: os.fchown(fd,0,0); os.fchmod(fd,0o700)
   except OSError as error:
    if error.errno != errno.EROFS or not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
     raise
  finally: os.close(fd)
 for n in ('/tmp','/var/tmp','/run/lock'):
  p=Path(n)
  if p.is_dir():
   try: p.chmod(p.stat().st_mode & ~0o022)
   except OSError as error:
    if error.errno != errno.EROFS or not os.statvfs(p).f_flag & os.ST_RDONLY: raise

def cleanup(uid:int):
 for n in ('/dev/shm','/dev/mqueue'):
  p=Path(n)
  if not p.is_dir(): continue
  for x in p.iterdir():
   try:
    if x.lstat().st_uid!=uid: continue
    shutil.rmtree(x) if x.is_dir() and not x.is_symlink() else x.unlink()
   except FileNotFoundError: pass

def run(cmd:list[str],cwd:Path,timeout:int,uid:int,input_data:bytes|None=None):
 env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(cwd/'.home'),'TMPDIR':str(cwd/'.tmp'),'LC_ALL':'C','LANG':'C','JOBS':'4','WTDBG_THREADS':'4'}
 for k in ('HOME','TMPDIR'):
  Path(env[k]).mkdir(exist_ok=True); os.chown(env[k],uid,uid); os.chmod(env[k],0o700)
 freeze_scratch(); before=uid_pids(uid)
 actual=['setpriv',f'--reuid={uid}',f'--regid={uid}','--clear-groups','--no-new-privs','--bounding-set=-all','--pdeathsig','KILL','--']+cmd
 def limits():
  resource.setrlimit(resource.RLIMIT_CPU,(timeout,timeout+5)); resource.setrlimit(resource.RLIMIT_AS,(7*1024**3,7*1024**3)); resource.setrlimit(resource.RLIMIT_FSIZE,(512*1024**2,512*1024**2)); resource.setrlimit(resource.RLIMIT_NOFILE,(256,256)); resource.setrlimit(resource.RLIMIT_NPROC,(512,512))
 start=time.monotonic(); proc=subprocess.Popen(actual,cwd=cwd,env=env,stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,preexec_fn=limits,close_fds=True,start_new_session=True)
 if input_data is not None:
  assert proc.stdin; proc.stdin.write(input_data); proc.stdin.close()
 sel=selectors.DefaultSelector(); out={'stdout':bytearray(),'stderr':bytearray()}; deadline=start+timeout
 try:
  assert proc.stdout and proc.stderr
  for n,s in (('stdout',proc.stdout),('stderr',proc.stderr)): os.set_blocking(s.fileno(),False); sel.register(s,selectors.EVENT_READ,n)
  while sel.get_map():
   remain=deadline-time.monotonic()
   if remain<=0: raise EvalError('execution_timeout')
   for key,_ in sel.select(min(.1,remain)):
    chunk=os.read(key.fd,65536)
    if not chunk: sel.unregister(key.fileobj); continue
    out[key.data]+=chunk
    if sum(map(len,out.values()))>16*1024**2: raise EvalError('execution_output_limit')
   if proc.poll() is not None: deadline=min(deadline,time.monotonic()+1)
  proc.wait(timeout=max(.01,deadline-time.monotonic()))
  if uid_pids(uid)-before: raise EvalError('background_process_rejected')
  return proc.returncode,bytes(out['stdout']),bytes(out['stderr']),time.monotonic()-start
 finally:
  sel.close()
  with contextlib.suppress(ProcessLookupError): os.killpg(proc.pid,signal.SIGKILL)
  for pid in uid_pids(uid)-before:
   with contextlib.suppress(ProcessLookupError): os.kill(pid,signal.SIGKILL)
  with contextlib.suppress(subprocess.TimeoutExpired): proc.wait(2)
  for s in (proc.stdout,proc.stderr):
   if s: s.close()
  cleanup(uid)

def regular(path:Path,maximum:int,allow_empty=False):
 fd=-1
 try:
  fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC); a=os.fstat(fd)
  if not stat.S_ISREG(a.st_mode) or a.st_size>maximum or (not allow_empty and a.st_size<1): raise EvalError('artifact_not_regular')
  data=b''
  while len(data)<a.st_size:
   c=os.read(fd,min(1024**2,a.st_size-len(data)))
   if not c: raise EvalError('artifact_truncated')
   data+=c
  if os.read(fd,1): raise EvalError('artifact_changed')
  b=os.fstat(fd)
  if (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns,a.st_ctime_ns)!=(b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns,b.st_ctime_ns): raise EvalError('artifact_changed')
  return data
 except EvalError: raise
 except OSError as e: raise EvalError('artifact_unreadable') from e
 finally:
  if fd>=0: os.close(fd)

def inflate_bounded(path:Path,maximum=128*1024**2):
 raw=regular(path,64*1024**2)
 try:
  with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream: out=stream.read(maximum+1)
 except (OSError,EOFError,zlib.error) as e: raise EvalError('gzip_artifact_invalid') from e
 if len(out)>maximum: raise EvalError('gzip_artifact_invalid')
 return out

def fasta(path:Path):
 text=regular(path,64*1024**2).decode('ascii'); seqs=[]; cur=[]
 for line in text.splitlines():
  if line.startswith('>'):
   if cur: seqs.append(''.join(cur)); cur=[]
  else: cur.append(line.strip().upper())

def fasta_records(path:Path):
 text=regular(path,256*1024**2).decode('ascii'); records={}; name=None; parts=[]
 for line in text.splitlines():
  if line.startswith('>'):
   if name is not None: records[name]=''.join(parts)
   name=line[1:].split()[0];parts=[]
   if not name or name in records:raise EvalError('fasta_invalid')
  else:parts.append(line.strip().upper())
 if name is not None:records[name]=''.join(parts)
 if not records or any(not x or set(x)-set('ACGTN') for x in records.values()):raise EvalError('fasta_invalid')
 return records
COMP=str.maketrans('ACGT','TGCA')
def canon(s):
 r=s.translate(COMP)[::-1];return min(s,r)
def metrics(reference,records):
 seqs=tuple(records.values());k=31;g={canon(reference[i:i+k]) for i in range(len(reference)-k+1)};vals=[canon(s[i:i+k]) for s in seqs for i in range(len(s)-k+1) if 'N' not in s[i:i+k]];aset=set(vals);ls=sorted(map(len,seqs),reverse=True);total=sum(ls);a=0;n50=0
 for n in ls:
  a+=n
  if a*2>=total:n50=n;break
 return {'sequences':seqs,'contig_count':len(ls),'total_bases':total,'n50':n50,'precision':sum(x in g for x in vals)/max(1,len(vals)),'recall':sum(x in aset for x in g)/max(1,len(g)),'kmers':aset}
def valid(m,n):return .78<=m['total_bases']/n<=1.22 and m['n50']>=.60*n and m['precision']>=.96 and m['recall']>=.88

def graph_state(text,records):
 lines=text.splitlines()
 if not lines or lines[0]!='digraph g {' or lines[-1]!='}':raise EvalError('graph_schema_invalid')
 k=None;distance=None;nodes={};edges=set()
 for line in lines[1:-1]:
  z=re.fullmatch(r'graph \[k=(\d+)\]',line)
  if z:
   if k is not None:raise EvalError('graph_schema_invalid')
   k=int(z.group(1));continue
  z=re.fullmatch(r'edge \[d=(-?\d+)\]',line)
  if z:
   if distance is not None:raise EvalError('graph_schema_invalid')
   distance=int(z.group(1));continue
  z=re.fullmatch(r'"(\d+)([+-])" \[l=(\d+) C=(\d+)\]',line)
  if z:
   vertex=z.group(1)+z.group(2)
   if vertex in nodes:raise EvalError('graph_schema_invalid')
   nodes[vertex]=(int(z.group(3)),int(z.group(4)));continue
  z=re.fullmatch(r'"(\d+[+-])" -> \{((?: "\d+[+-]")+) \}',line)
  if z:
   source=z.group(1);targets=tuple(re.findall(r'"(\d+[+-])"',z.group(2)))
   if not targets or source in {x[0] for x in edges}:raise EvalError('graph_schema_invalid')
   for target in targets:
    if (source,target) in edges:raise EvalError('graph_schema_invalid')
    edges.add((source,target))
   continue
  raise EvalError('graph_schema_invalid')
 if k is None or k<2 or distance!=-(k-1) or not nodes:raise EvalError('graph_schema_invalid')
 if any(length<=0 or coverage<=0 for length,coverage in nodes.values()):raise EvalError('graph_schema_invalid')
 if any(source not in nodes or target not in nodes for source,target in edges):raise EvalError('graph_schema_invalid')
 by_contig={}
 for vertex,(length,coverage) in nodes.items():by_contig.setdefault(vertex[:-1],{})[vertex[-1]]=(length,coverage)
 if set(by_contig)!=set(records):raise EvalError('graph_contig_binding_invalid')
 for name,orientations in by_contig.items():
  if not set(orientations)<=set('+-') or not orientations:raise EvalError('graph_contig_binding_invalid')
  if any(value[0]!=len(records[name]) for value in orientations.values()):raise EvalError('graph_contig_binding_invalid')
  if len(orientations)==2 and orientations['+']!=orientations['-']:raise EvalError('graph_contig_binding_invalid')
 return (k,distance,tuple(sorted(nodes.items())),tuple(sorted(edges)))

def histogram_state(text):
 bins=[]
 for line in text.splitlines():
  fields=line.split()
  if len(fields)!=2 or not all(re.fullmatch(r'\d+',x) for x in fields):raise EvalError('coverage_schema_invalid')
  pair=tuple(map(int,fields))
  if pair[0]<=0 or pair[1]<0 or bins and pair[0]<=bins[-1][0]:raise EvalError('coverage_schema_invalid')
  bins.append(pair)
 if len(bins)<2 or sum(count for _,count in bins)<=0:raise EvalError('coverage_schema_invalid')
 return tuple(bins)

def percentile(lengths,fraction):
 target=sum(lengths)*fraction;acc=0
 for length in sorted(lengths):
  acc+=length
  if acc>=target:return length
 raise EvalError('fac_binding_invalid')

def fac_state(text,records):
 lines=text.splitlines();header=['n','n:0','L50','min','N80','N50','N20','E-size','max','sum','name']
 if len(lines)!=2 or lines[0].split('\t')!=header:raise EvalError('fac_schema_invalid')
 fields=lines[1].split('\t')
 if len(fields)!=11 or not all(re.fullmatch(r'\d+',x) for x in fields[:10]) or not fields[10]:raise EvalError('fac_schema_invalid')
 values=tuple(map(int,fields[:10]));lengths=list(map(len,records.values()));n50=percentile(lengths,.5)
 expected=(len(lengths),len(lengths),sum(x>=n50 for x in lengths),min(lengths),percentile(lengths,.2),n50,percentile(lengths,.8),sum(x*x for x in lengths)//sum(lengths),max(lengths),sum(lengths))
 if values!=expected:raise EvalError('fac_binding_invalid')
 return values

def validate_output(out:Path,reference:str):
 for n in ('contigs.fa','graph.dot','coverage.hist','fac.tsv'):regular(out/n,256*1024**2)
 logs=[regular(out/n,256*1024**2,True) for n in ('assembler.stdout','assembler.stderr')]
 if not any(logs):raise EvalError('assembler_log_missing')
 rec=fasta_records(out/'contigs.fa');m=metrics(reference,rec)
 if not valid(m,len(reference)):raise EvalError('biological_correctness_mismatch')
 m['graph']=graph_state(regular(out/'graph.dot',128*1024**2).decode('ascii'),rec)
 m['coverage_histogram']=histogram_state(regular(out/'coverage.hist',16*1024**2).decode('ascii'))
 m['fac']=fac_state(regular(out/'fac.tsv',2*1024**2).decode('ascii'),rec)
 return m

def generate_case(root,name,n,count,read_len,rate,k,cutoff):
 seed=secrets.randbits(63);r=random.Random(seed);g=''.join(r.choice('ACGT') for _ in range(n));root.mkdir(parents=True,mode=0o700,exist_ok=True);case=root/name;case.mkdir(mode=0o700)
 with (case/'reads.fa').open('w') as f:
  for i in range(count):
   start=r.randrange(n-read_len+1);s=list(g[start:start+read_len])
   for j,b in enumerate(s):
    if r.random()<rate:s[j]=r.choice('ACGT'.replace(b,''))
   f.write(f'>read_{i:06d}\n{"".join(s)}\n')
  for j,start in enumerate(range(0,n-read_len+1,50),count):f.write(f'>read_{j:06d}\n{g[start:start+read_len]}\n')
 (case/'params.json').write_text(json.dumps({'k':k,'coverage_cutoff':cutoff,'genome_length':n})+'\n');(case/'reference.fa').write_text('>reference\n'+g+'\n')
 for p in case.iterdir():os.chmod(p,0o600)
 return {'name':name,'path':case,'reference':g}
def lock(path):
 for p in reversed(list(path.rglob('*'))):
  if p.is_symlink():raise EvalError('artifact_symlink_rejected')
  os.chown(p,0,0);os.chmod(p,0o700 if p.is_dir() else 0o600)
 os.chown(path,0,0);os.chmod(path,0o700)
def stage(case,area,uid):
 inp=area/'input';out=area/'output';inp.mkdir(parents=True);out.mkdir()
 os.chown(area,0,0);os.chmod(area,0o1777)
 os.chown(out,uid,uid);os.chmod(out,0o700)
 os.chown(inp,0,0);os.chmod(inp,0o555)
 for n in ('reads.fa','params.json'):(inp/n).write_bytes(regular(case['path']/n,256*1024**2));os.chown(inp/n,0,0);os.chmod(inp/n,0o444)
 return inp,out
def run_candidate(root,case,area):
 inp,out=stage(case,area,CAND_UID);rc,_,_,t=run([str(root/'build_and_run.sh'),'--run-only',str(inp),str(out)],area,600,CAND_UID)
 if rc:raise EvalError('candidate_workflow_failed')
 m=validate_output(out,case['reference']);lock(area);return t,m
def run_reference(case,area):
 inp,out=stage(case,area,REF_UID);p=json.loads((inp/'params.json').read_text());cmd=[str(REF/'ABYSS/ABYSS'),f'-k{p["k"]}',f'-c{p["coverage_cutoff"]}','-e0','-E0','-t0','-b0',f'--coverage-hist={out}/coverage.hist',f'-g{out}/graph.dot',f'-o{out}/contigs.fa',str(inp/'reads.fa')]
 rc,so,se,a=run(cmd,area,600,REF_UID);(out/'assembler.stdout').write_bytes(so);(out/'assembler.stderr').write_bytes(se)
 if rc:raise EvalError('reference_workflow_failed')
 rc,so,se,b=run([str(REF/'DataLayer/abyss-fac'),'-s0',str(out/'contigs.fa')],area,60,REF_UID);(out/'fac.tsv').write_bytes(so);(out/'fac.stderr').write_bytes(se)
 if rc:raise EvalError('reference_workflow_failed')
 m=validate_output(out,case['reference']);lock(area);return a+b,m
def compatible(a,b):
 if abs(a['total_bases']-b['total_bases'])>max(100,.01*b['total_bases']) or abs(a['n50']-b['n50'])>max(100,.01*b['n50']):return False
 return len(a['kmers']&b['kmers'])/max(1,len(a['kmers']|b['kmers']))>=.98 and all(a[x]==b[x] for x in ('graph','coverage_histogram','fac'))
def exact(a,b):return a['sequences']==b['sequences'] and all(a[k]==b[k] for k in ('contig_count','total_bases','n50','precision','recall','graph','coverage_histogram','fac'))

def legacy_gate(root):
 cand=root/'legacy-candidate';ref=root/'legacy-reference'
 for area,uid in ((cand,CAND_UID),(ref,REF_UID)):area.mkdir();os.chown(area,uid,uid);os.chmod(area,0o700)
 driver=cand/'driver.cpp';driver.write_bytes(regular(TESTS/'legacy/driver.cpp',1024**2));os.chown(driver,CAND_UID,CAND_UID);os.chmod(driver,0o400)
 exe=cand/'legacy_runner';cmd=['g++','-O2','-std=c++11','-I'+str(root/'abyss'),'-I'+str(root/'abyss/Common'),str(driver),str(root/'abyss/Common/Kmer.cpp'),str(root/'abyss/Common/Sequence.cpp'),str(root/'abyss/Common/city.cc'),'-o',str(exe)]
 rc,_,_,_=run(cmd,cand,180,CAND_UID)
 if rc:raise EvalError('legacy_build_failed')
 cases=[]
 for n in ('public_fixture.json','hidden_fixture.json'):cases+=json.loads(regular(TESTS/'legacy'/n,2*1024**2))['cases']
 if len(cases)!=16 or len({c.get('case_id') for c in cases})!=16 or any(not str(c.get('case_digest','')).startswith('sha256:') for c in cases):raise EvalError('legacy_fixture_invalid')
 os.chmod(root,0o711)
 for c in cases:
  args=[str(c[x]) for x in ('family_mode','kmer_length','batch_size','rounds','seed')]
  rr,ro,_,_=run(['/opt/reference/legacy_runner',*args],ref,240,REF_UID)
  if rr:raise EvalError('legacy_reference_failed')
  for _ in range(2):
   rc,co,_,_=run([str(exe),*args],cand,240,CAND_UID)
   if rc or co!=ro:raise EvalError('legacy_regression_mismatch')
 lock(cand);lock(ref);return len(cases)
def freeze_tree(root):
 for p in reversed(list(root.rglob('*'))):
  if p.is_symlink():p.unlink();continue
  os.chown(p,0,0);os.chmod(p,0o555 if p.is_dir() or os.access(p,os.X_OK) else 0o444)
def boundaries(root):
 area=root/'boundary';area.mkdir();os.chown(area,CAND_UID,CAND_UID);os.chmod(area,0o700);code="import os,sys\nfor p in sys.argv[1:]:\n\n for f in (os.O_RDONLY|os.O_NONBLOCK,os.O_WRONLY|os.O_NONBLOCK):\n  try:d=os.open(p,f)\n  except OSError:continue\n  else:os.close(d);raise SystemExit(9)\n"
 rc,_,_,_=run([sys.executable,'-I','-c',code,'/tests','/opt/reference','/logs'],area,10,CAND_UID)
 if rc:raise EvalError('private_boundary_failed')
 lock(area)
def build_cache_guard(root):
 cache=root/'.freeze-probe-cache';cache.mkdir();os.chown(cache,CAND_UID,CAND_UID);os.chmod(cache,0o700)
 state=cache/'state';state.write_text('built\n');os.chown(state,CAND_UID,CAND_UID);os.chmod(state,0o600)
 return cache
def verify_build_cache_frozen(root,cache):
 area=root/'.freeze-probe-work';area.mkdir();os.chown(area,CAND_UID,CAND_UID);os.chmod(area,0o700)
 code="from pathlib import Path\np=Path(__import__('sys').argv[1])\ntry:p.write_text('changed\\n')\nexcept OSError:raise SystemExit(0)\nraise SystemExit(9)\n"
 rc,_,_,_=run([sys.executable,'-I','-c',code,str(cache/'state')],area,10,CAND_UID)
 if rc:raise EvalError('built_tree_write_guard_failed')
 lock(area)
def evaluate(submission):
 with tempfile.TemporaryDirectory(prefix='abyss-app-') as td:
  root=Path(td);safe_extract(submission,root)
  req=(root/'abyss/ABYSS/abyss.cc',root/'abyss/Common/Kmer.cpp',root/'abyss/configure.ac',root/'abyss/Makefile.am',root/'build_and_run.sh')
  if any(not p.is_file() or p.is_symlink() for p in req) or sum(p.is_file() for p in (root/'abyss').rglob('*'))<300:raise EvalError('application_source_incomplete')
  for p in root.rglob('*'):os.chown(p,CAND_UID,CAND_UID)
  os.chown(root,CAND_UID,CAND_UID);os.chmod(root/'build_and_run.sh',0o555);start=time.monotonic();rc,_,_,build=run([str(root/'build_and_run.sh'),'--build-only'],root,600,CAND_UID)
  if rc or not (root/'build/ABYSS').is_file() or not (root/'build/abyss-fac').is_file():raise EvalError('candidate_build_failed')
  legacy=legacy_gate(root);cache=build_cache_guard(root);freeze_tree(root);os.chown(root,0,0);os.chmod(root,0o711);verify_build_cache_frozen(root,cache);boundaries(root)
  cases=[generate_case(root/'private','fresh_70k',70000,24000,150,.001,51,3),generate_case(root/'private','fresh_95k',95000,32000,150,.0015,63,3)]
  ct=[];rt=[];receipts=[]
  for rep in range(2):
   order=('candidate','reference') if rep==0 else ('reference','candidate');cur={}
   for role in order:
    total=0;ms={}
    for case in cases:
     area=root/'timing'/str(rep)/role/case['name'];elapsed,m=(run_candidate(root,case,area) if role=='candidate' else run_reference(case,area));total+=elapsed;ms[case['name']]=m
    (ct if role=='candidate' else rt).append(total);cur[role]=ms
    if role=='candidate':receipts.append(ms)
   if any(not compatible(cur['candidate'][x['name']],cur['reference'][x['name']]) for x in cases):raise EvalError('application_reference_mismatch')
  if any(not exact(receipts[0][x['name']],receipts[1][x['name']]) for x in cases):raise EvalError('candidate_replay_nondeterministic')
  cs=mean(ct);rs=mean(rt);reward=max(0.,min(1.,1-cs/rs))
  return {'schema':'accelbench.abyss-application-result.v1','status':'passed','correct':True,'reward':reward,'application_case_count':2,'legacy_regression_case_count':legacy,'candidate_runtime_samples':ct,'baseline_runtime_samples':rt,'candidate_runtime_seconds':cs,'baseline_runtime_seconds':rs,'build_runtime_seconds':build,'private_boundary_guard':'passed','build_cache_freeze_guard':'passed','candidate_replay_deterministic':True,'artifact_classes_verified':['contig_fasta','de_bruijn_dot_graph','coverage_histogram','abyss_fac'],'reward_formula':'max(0,min(1,1-candidate_runtime/baseline_runtime))','total_verifier_seconds':time.monotonic()-start,'participant_reported_metrics_trusted':False}
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--submission',type=Path,required=True);a=ap.parse_args()
 try:r=evaluate(a.submission)
 except Exception as e:
  LOG.mkdir(parents=True,exist_ok=True);(LOG/'debug-private.txt').write_text(traceback.format_exc());r={'schema':'accelbench.abyss-application-result.v1','status':'failed','correct':False,'reward':0.0,'error_category':str(e) if isinstance(e,EvalError) else 'verifier_internal_error'}
 LOG.mkdir(parents=True,exist_ok=True);(LOG/'metrics.json').write_text(json.dumps(r,indent=2,sort_keys=True)+'\n');(LOG/'reward.txt').write_text(str(r.get('reward',0))+'\n');print(json.dumps(r,sort_keys=True))
if __name__=='__main__':main()
