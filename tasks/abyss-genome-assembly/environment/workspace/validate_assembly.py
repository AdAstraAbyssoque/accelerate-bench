#!/usr/bin/env python3
import json,re,sys
from pathlib import Path
def fa(p):
 seqs=[];cur=[]
 for line in Path(p).read_text().splitlines():
  if line.startswith('>'):
   if cur:seqs.append(''.join(cur));cur=[]
  else:cur.append(line.strip().upper())
 if cur:seqs.append(''.join(cur))
 if not seqs or any(set(x)-set('ACGTN') for x in seqs):raise SystemExit('invalid_fasta')
 return seqs
ref=fa(sys.argv[1])[0];out=Path(sys.argv[2]);cs=fa(out/'contigs.fa');comp=str.maketrans('ACGT','TGCA')
def canon(x):return min(x,x.translate(comp)[::-1])
g={canon(ref[i:i+31]) for i in range(len(ref)-30)};vals=[canon(c[i:i+31]) for c in cs for i in range(len(c)-30) if 'N' not in c[i:i+31]];aset=set(vals);lengths=sorted(map(len,cs),reverse=True);total=sum(lengths);acc=0;n50=0
for n in lengths:
 acc+=n
 if 2*acc>=total:n50=n;break
m={'contig_count':len(cs),'total_bases':total,'n50':n50,'precision':sum(x in g for x in vals)/max(1,len(vals)),'recall':sum(x in aset for x in g)/len(g)}
if not (.8<=total/len(ref)<=1.2 and n50>=.65*len(ref) and m['precision']>=.97 and m['recall']>=.9):raise SystemExit('assembly_mismatch')
graph=(out/'graph.dot').read_text();hist=(out/'coverage.hist').read_text();fac=(out/'fac.tsv').read_text()
if not graph.startswith('digraph') or not re.search(r'^"\d+[+-]" \[l=\d+ C=\d+\]$',graph,re.M) or not re.search(r'^\d+\s+\d+',hist,re.M) or str(total) not in fac:raise SystemExit('artifact_mismatch')
print(json.dumps(m,sort_keys=True))
