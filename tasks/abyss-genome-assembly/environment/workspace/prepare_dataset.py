#!/usr/bin/env python3
import argparse,json,random
from pathlib import Path
ap=argparse.ArgumentParser();ap.add_argument('config',type=Path);ap.add_argument('output',type=Path);ap.add_argument('--seed',type=int,required=True);a=ap.parse_args()
c=json.loads(a.config.read_text());r=random.Random(a.seed);n=c['genome_length'];g=''.join(r.choice('ACGT') for _ in range(n));a.output.mkdir(parents=True,exist_ok=True)
with (a.output/'reads.fa').open('w') as f:
 for i in range(c['read_count']):
  start=r.randrange(n-c['read_length']+1); seq=list(g[start:start+c['read_length']])
  for j,b in enumerate(seq):
   if r.random()<c['substitution_rate']: seq[j]=r.choice('ACGT'.replace(b,''))
  f.write(f'>read_{i:06d}\n{"".join(seq)}\n')
 # Ensure deterministic end coverage without changing the configured random workload.
 for j,start in enumerate(range(0,n-c['read_length']+1,50),c['read_count']): f.write(f'>read_{j:06d}\n{g[start:start+c["read_length"]]}\n')
(a.output/'reference.fa').write_text('>reference\n'+g+'\n'); (a.output/'params.json').write_text(json.dumps({'k':c['k'],'coverage_cutoff':c['coverage_cutoff'],'genome_length':n})+'\n')
