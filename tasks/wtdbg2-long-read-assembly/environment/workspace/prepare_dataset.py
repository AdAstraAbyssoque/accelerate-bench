#!/usr/bin/env python3
import argparse,json,random,secrets
from pathlib import Path

def mutate(seq,rng,sub_rate,indel_rate):
 out=[]
 for b in seq:
  if rng.random()<indel_rate: continue
  if rng.random()<sub_rate: b=rng.choice('ACGT'.replace(b,''))
  out.append(b)
  if rng.random()<indel_rate: out.append(rng.choice('ACGT'))
 return ''.join(out)

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('config',type=Path); ap.add_argument('output',type=Path); ap.add_argument('--seed',type=int)
 a=ap.parse_args(); c=json.loads(a.config.read_text()); seed=a.seed if a.seed is not None else secrets.randbits(63); r=random.Random(seed)
 n=int(c['genome_length']); genome=''.join(r.choice('ACGT') for _ in range(n)); a.output.mkdir(parents=True,exist_ok=True)
 (a.output/'genome_size.txt').write_text(str(n)+'\n'); (a.output/'reference.fa').write_text('>reference\n'+genome+'\n')
 circular=genome+genome
 with (a.output/'reads.fa').open('w') as f:
  for i in range(int(c['read_count'])):
   length=int(c['read_length'])+r.randrange(-int(c['length_jitter']),int(c['length_jitter'])+1); start=r.randrange(n)
   seq=mutate(circular[start:start+length],r,float(c['substitution_rate']),float(c['indel_rate']))
   f.write(f'>read_{i:05d}\n{seq}\n')
 (a.output/'dataset.json').write_text(json.dumps({'family':c['family'],'genome_length':n,'read_count':int(c['read_count']),'seed':seed},sort_keys=True)+'\n')
if __name__=='__main__': main()
