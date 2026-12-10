"""Deterministic JC69 alignment generation and full MC3 analysis commands."""
import math,random,re
from pathlib import Path

def simulated(recipe):
 rng=random.Random(recipe['alignment_seed']);n=recipe['ntax'];sites=recipe['sites'];rows={}
 def evolve(parent,length):
  same=.25+.75*math.exp(-4*length/3)
  return ''.join(c if rng.random()<same else rng.choice([v for v in 'ACGT' if v!=c]) for c in parent)
 def branch(ids,parent):
  child=evolve(parent,recipe['branch_scale']*rng.uniform(.025,.12))
  if len(ids)==1:rows[ids[0]]=child;return
  middle=len(ids)//2;branch(ids[:middle],child);branch(ids[middle:],child)
 branch(list(range(n)),''.join(rng.choice('ACGT') for _ in range(sites)))
 return [(f'taxon_{i+1:02}',rows[i]) for i in range(n)]

def nexus(rows):
 return '#NEXUS\nbegin data;\ndimensions ntax=%d nchar=%d;\nformat datatype=dna missing=? gap=-;\nmatrix\n%s\n;\nend;\n'%(len(rows),len(rows[0][1]),'\n'.join(name+' '+seq for name,seq in rows))

def control(recipe,input_path,final=None,append=False):
 generations=recipe['generations'] if final is None else final
 return f'''#NEXUS
begin mrbayes;
set autoclose=yes nowarn=yes precision=15 seed={recipe['seed']} swapseed={recipe['swapseed']};
execute {input_path};
lset nst=1 rates=equal;
prset statefreqpr=fixed(equal) brlenspr=unconstrained:exp(10);
mcmcp ngen={generations} samplefreq={recipe['samplefreq']} printfreq={recipe['diagnfreq']} diagnfreq={recipe['diagnfreq']} nruns=2 nchains=4 temp={recipe['temperature']:.17g} savebrlens=yes checkpoint=yes checkfreq={recipe['checkpoint']} runidseed={recipe['runidseed']} filename=analysis;
mcmc append={'yes' if append else 'no'};
sump burninfrac=0.25;
sumt burninfrac=0.25 minpartfreq=0;
quit;
end;
'''
