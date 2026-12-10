"""Shared public/private assembly validation; no private inputs."""
from __future__ import annotations
import gzip, io, os, re, stat, zlib
from pathlib import Path

class EvalError(RuntimeError): pass

def regular(path:Path,maximum:int):
 fd=-1
 try:
  fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC); a=os.fstat(fd)
  if not stat.S_ISREG(a.st_mode) or not 1<=a.st_size<=maximum: raise EvalError('artifact_not_regular')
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
 if cur: seqs.append(''.join(cur))
 if not seqs or any(not s or set(s)-set('ACGT') for s in seqs): raise EvalError('assembly_fasta_invalid')
 return seqs

def fasta_records(path:Path):
 text=regular(path,256*1024**2).decode('ascii'); records={}; name=None; parts=[]
 for line in text.splitlines():
  if line.startswith('>'):
   if name is not None: records[name]=''.join(parts)
   name=line[1:].split()[0]; parts=[]
   if not name or name in records: raise EvalError('reads_fasta_invalid')
  else: parts.append(line.strip().upper())
 if name is not None: records[name]=''.join(parts)
 if not records or any(not s or set(s)-set('ACGT') for s in records.values()): raise EvalError('reads_fasta_invalid')
 return records

def read_span_ok(records:dict[str,str],rid:str,beg:int,span:int):
 return rid in records and beg>=0 and span>0 and (beg+span)*256<=(len(records[rid])//256)*256

def expected_layout_segment(records:dict[str,str],rid:str,direction:str,beg:int,span:int):
 if rid not in records or direction not in '+-' or beg<0 or span<=0 or beg%256 or span%256: raise EvalError('layout_segment_invalid')
 seq=records[rid]
 if beg>=len(seq) or beg+span>((len(seq)+255)//256)*256: raise EvalError('layout_segment_invalid')
 piece=seq[beg:beg+span]
 return piece if direction=='+' else piece.translate(COMP)[::-1]

def parse_intermediates(output:Path,records:dict[str,str]):
 input_ids=set(records); nodes_text=regular(output/'assembly.1.nodes',128*1024**2).decode('ascii'); node_ids=set(); node_reads=set(); node_relations=set()
 token_re=re.compile(r'^(?P<read>.+)_(?P<direction>[FR])_(?P<beg>\d+)_(?P<span>\d+)\*?$')
 for line in nodes_text.splitlines():
  f=line.split('\t')
  node_match=re.fullmatch(r'(N\d+)\*?',f[0]) if f else None
  node_id=node_match.group(1) if node_match else None
  if len(f)<3 or node_id is None or int(f[1])!=len(f)-2 or node_id in node_ids: raise EvalError('nodes_schema_invalid')
  node_ids.add(node_id)
  for token in f[2:]:
   m=token_re.fullmatch(token)
   if not m or not read_span_ok(records,m.group('read'),int(m.group('beg')),int(m.group('span'))): raise EvalError('nodes_read_binding_invalid')
   node_reads.add(m.group('read'))
   node_relations.add((node_id,m.group('read'),m.group('direction'),int(m.group('beg')),int(m.group('span'))))
 reads_text=regular(output/'assembly.1.reads',128*1024**2).decode('ascii'); seen=set(); mapped_nodes=set(); read_relations=set()
 for line in reads_text.splitlines():
  f=line.split('\t')
  if len(f)<4 or f[0] not in input_ids or f[0] in seen or not f[1].isdigit() or int(f[1])!=(len(records[f[0]])//256)*256 or not f[2].isdigit() or int(f[2])!=len(f)-3: raise EvalError('reads_schema_invalid')
  seen.add(f[0])
  for token in f[3:]:
   m=re.fullmatch(r'(N\d+)[*!]?:([FR])_(\d+)_(\d+)',token)
   if not m: raise EvalError('reads_node_binding_invalid')
   if m.group(1) not in node_ids or not read_span_ok(records,f[0],int(m.group(3)),int(m.group(4))): raise EvalError('reads_node_binding_invalid')
   mapped_nodes.add(m.group(1))
   read_relations.add((m.group(1),f[0],m.group(2),int(m.group(3)),int(m.group(4))))
 if seen!=input_ids or node_reads-seen or node_relations!=read_relations or len(mapped_nodes)<max(1,len(node_ids)//2): raise EvalError('reads_accounting_mismatch')
 layout=inflate_bounded(output/'assembly.ctg.lay.gz'); layout_ids=set(); contigs=edges=segments=0
 for raw in layout.decode('ascii').splitlines():
  if raw.startswith('>ctg'):
   if not re.match(r'^>ctg\S+ nodes=\d+ len=\d+$',raw): raise EvalError('layout_schema_invalid')
   contigs+=1
  elif raw.startswith('E\t'):
   f=raw.split('\t')
   if len(f)!=6 or not re.fullmatch(r'N\d+',f[2]) or not re.fullmatch(r'N\d+',f[4]) or f[2] not in node_ids or f[4] not in node_ids or f[3] not in '+-' or f[5] not in '+-': raise EvalError('layout_edge_invalid')
   edges+=1
  elif raw.startswith(('S\t','s\t')):
   f=raw.split('\t')
   if len(f)!=6 or not f[3].isdigit() or not f[4].isdigit() or f[5]!=expected_layout_segment(records,f[1],f[2],int(f[3]),int(f[4])): raise EvalError('layout_segment_invalid')
   layout_ids.add(f[1]); segments+=1
  elif raw.strip(): raise EvalError('layout_schema_invalid')
 if contigs<1 or edges<1 or segments<1 or len(layout_ids)<max(1,int(.10*len(input_ids))): raise EvalError('layout_incomplete')
 dot=inflate_bounded(output/'assembly.ctg.dot.gz').decode('ascii'); dot_nodes=set(re.findall(r'\b(N\d+):',dot))
 if not dot.startswith('digraph {') or not dot.rstrip().endswith('}') or not re.search(r'^F\d+ \[label=',dot,re.M) or not dot_nodes or not dot_nodes<=node_ids: raise EvalError('dot_graph_invalid')
 return {'node_count':len(node_ids),'read_count':len(seen),'layout_contigs':contigs,'layout_edges':edges,'layout_segments':segments}
COMP=str.maketrans('ACGT','TGCA')
def canon(s):
 r=s.translate(COMP)[::-1]; return min(s,r)
def assembly_metrics(reference:str,contigs:list[str]):
 k=31; g={canon(reference[i:i+k]) for i in range(len(reference)-k+1)}; vals=[canon(c[i:i+k]) for c in contigs for i in range(len(c)-k+1)]; aset=set(vals)
 lengths=sorted(map(len,contigs),reverse=True); total=sum(lengths); acc=0; n50=0
 for n in lengths:
  acc+=n
  if acc*2>=total: n50=n; break
 return {'contig_count':len(lengths),'total_bases':total,'n50':n50,'precision':sum(x in g for x in vals)/max(1,len(vals)),'recall':sum(x in aset for x in g)/max(1,len(g)),'kmers':aset,'sequences':tuple(contigs)}

def biology_ok(m, reference_length:int):
 ratio=m['total_bases']/reference_length
 return .80<=ratio<=1.20 and m['n50']>=reference_length*.65 and m['precision']>=.94 and m['recall']>=.85

def validate_output(output:Path,reference:str,records:dict[str,str]):
 required=['assembly.1.nodes','assembly.1.reads','assembly.ctg.dot.gz','assembly.ctg.lay.gz','assembly.ctg.fa','assembler.stderr','consensus.stderr']
 for n in required: regular(output/n,128*1024**2)
 structure=parse_intermediates(output,records)
 m=assembly_metrics(reference,fasta(output/'assembly.ctg.fa'))
 if not biology_ok(m,len(reference)): raise EvalError('biological_correctness_mismatch')
 m.update(structure)
 return m
