"""Independent JC69 pruning and complete sampled-tree structure checks."""
import math,re
from dataclasses import dataclass
import numpy as np

@dataclass
class Node:
 children:list
 taxon:int|None=None
 length:float=0.

def parse_tree(text,ntax):
 text=re.sub(r'\[[^\]]*\]','',text)
 tokens=re.findall(r'[(),:;]|[^\s(),:;]+',text);position=0;leaves=[];nodes=0
 def parse(depth=0):
  nonlocal position,nodes
  nodes+=1
  if depth>ntax or nodes>2*ntax:raise ValueError('tree_depth_or_size')
  if tokens[position]=='(':
   position+=1;children=[parse(depth+1)]
   while tokens[position]==',':position+=1;children.append(parse(depth+1))
   if tokens[position]!=')' or not 2<=len(children)<=3:raise ValueError('tree_children')
   position+=1;node=Node(children)
  else:
   taxon=int(tokens[position]);position+=1;leaves.append(taxon);node=Node([],taxon)
  if position<len(tokens) and tokens[position]==':':
   position+=1;node.length=float(tokens[position]);position+=1
   if not math.isfinite(node.length) or node.length<0:raise ValueError('branch_length_invalid')
  return node
 root=parse()
 if tokens[position:]!=[';'] or sorted(leaves)!=list(range(1,ntax+1)):raise ValueError('complete_taxon_set_invalid')
 if len(root.children)!=3 or any(len(n.children)!=2 for n in walk(root) if n is not root and n.children):raise ValueError('unrooted_binary_tree_required')
 return root

def walk(root):
 yield root
 for child in root.children:yield from walk(child)

def splits(root,ntax):
 result={};alltaxa=frozenset(range(1,ntax+1))
 def descend(node):
  taxa=frozenset([node.taxon]) if node.taxon is not None else frozenset().union(*(descend(c) for c in node.children))
  if node is not root:
   a,b=tuple(sorted(taxa)),tuple(sorted(alltaxa-taxa));key=min(a,b,key=lambda x:(len(x),x))
   if key in result:raise ValueError('duplicate_tree_split')
   result[key]=node.length
  return taxa
 descend(root)
 if len(result)!=2*ntax-3:raise ValueError('branch_count_mismatch')
 return result

def alignment(nexus):
 match=re.search(r'\bmatrix\b(.*?);',nexus,re.I|re.S)
 if not match:raise ValueError('alignment_matrix_missing')
 rows=[]
 for line in re.sub(r'\[[^\]]*\]','',match[1]).splitlines():
  parts=line.split()
  if parts:rows.append((parts[0],''.join(parts[1:]).upper()))
 if len({x[0] for x in rows})!=len(rows) or len({len(x[1]) for x in rows})!=1:raise ValueError('alignment_shape')
 return rows

IUPAC={'A':'A','C':'C','G':'G','T':'T','R':'AG','Y':'CT','M':'AC','K':'GT','S':'CG','W':'AT','H':'ACT','B':'CGT','V':'ACG','D':'AGT','N':'ACGT','?':'ACGT','-':'ACGT'}

def patterns(rows):
 chars=np.array([list(row[1]) for row in rows]);unique,counts=np.unique(chars.T,axis=0,return_counts=True)
 leaves=[]
 for column in unique.T:
  a=np.zeros((len(unique),4))
  for i,char in enumerate(column):
   if char not in IUPAC:raise ValueError('unknown_nucleotide')
   for c in IUPAC[char]:a[i,'ACGT'.index(c)]=1.
  leaves.append(a)
 return leaves,counts

def jc69_log_likelihood(root,encoded):
 leaves,counts=encoded
 def prune(node):
  if node.taxon is not None:return leaves[node.taxon-1].copy(),np.zeros(len(counts))
  product=np.ones((len(counts),4));logscale=np.zeros(len(counts))
  for child in node.children:
   conditional,scale=prune(child);decay=math.exp(-4*child.length/3)
   product*=decay*conditional+(1-decay)*conditional.sum(axis=1)[:,None]/4
   logscale+=scale
  normal=product.max(axis=1)
  if np.any(normal<=0):raise ValueError('zero_likelihood')
  product/=normal[:,None];logscale+=np.log(normal)
  return product,logscale
 conditional,scale=prune(root)
 return float(np.dot(np.log(conditional.mean(axis=1))+scale,counts))

def parameter_rows(text):
 lines=[line for line in text.splitlines() if line.strip() and not line.startswith('[')]
 header=lines[0].split();out=[]
 for line in lines[1:]:
  values=list(map(float,line.split()))
  if len(values)!=len(header) or not all(math.isfinite(v) for v in values):raise ValueError('parameter_row_invalid')
  out.append(dict(zip(header,values)))
 return out

def trees(text,ntax):
 out={}
 for generation,tree in re.findall(r'tree\s+gen\.(\d+)\s*=\s*(.*?;)',text,re.I|re.S):
  generation=int(generation)
  if generation in out:raise ValueError('duplicate_generation')
  out[generation]=parse_tree(tree,ntax)
 return out

def complete_analysis(outputs,rows,recipe):
 """Recompute every sampled likelihood, branch prior and posterior split count."""
 from collections import Counter
 ntax=len(rows);encoded=patterns(rows);expected=list(range(0,recipe['generations']+1,recipe['samplefreq']))
 prior_constant=(2*ntax-3)*math.log(10)-sum(math.log(i) for i in range(1,2*ntax-4,2))
 pooled_lengths=[];split_counts=Counter();max_error=0.;total_samples=0;posterior_samples=0
 for run in (1,2):
  parameters=parameter_rows(outputs[f'.run{run}.p']);sampled=trees(outputs[f'.run{run}.t'],ntax)
  if [row['Gen'] for row in parameters]!=expected or sorted(sampled)!=expected:raise ValueError('sample_generation_coverage')
  burnin=len(expected)//4
  for index,row in enumerate(parameters):
   tree=sampled[int(row['Gen'])];branches=splits(tree,ntax);length=sum(branches.values())
   error=abs(jc69_log_likelihood(tree,encoded)-row['lnLike']);max_error=max(max_error,error)
   # Upstream bayes.h uses float CLFlt even with SIMD disabled. This
   # supplementary double-pruning tolerance allows its accumulated scaling
   # error. Candidate/reference and repeat comparisons remain separate gates.
   if error>.02*max(1,len(rows[0][1])/1000):raise ValueError('sample_likelihood_mismatch')
   if abs(length-row['TL'])>1e-10 or abs(prior_constant-10*length-row['lnPrior'])>1e-9:raise ValueError('branch_prior_or_length_mismatch')
   total_samples+=1
   if index>=burnin:
    pooled_lengths.append(length);posterior_samples+=1
    split_counts.update(key for key in branches if 1<len(key)<ntax-1)
 pstat=[line.split() for line in outputs['.pstat'].splitlines() if line.startswith('TL\t')]
 if len(pstat)!=1:raise ValueError('posterior_length_summary_missing')
 summary=list(map(float,pstat[0][1:]));values=np.array(pooled_lengths)
 if not all(math.isfinite(x) for x in summary) or abs(summary[0]-values.mean())>1e-10 or abs(summary[1]-values.var(ddof=1))>1e-10:raise ValueError('posterior_moments_mismatch')
 if not summary[2]<=summary[4]<=summary[3] or min(summary[5:])<=0:raise ValueError('posterior_diagnostics_invalid')
 partitions={}
 for line in outputs['.parts'].splitlines():
  fields=line.split()
  if len(fields)==2 and fields[0].isdigit():
   if len(fields[1])!=ntax or set(fields[1])-set('.*'):raise ValueError('partition_encoding_invalid')
   a=tuple(i+1 for i,c in enumerate(fields[1]) if c=='*');b=tuple(i+1 for i,c in enumerate(fields[1]) if c=='.')
   partitions[int(fields[0])]=min(a,b,key=lambda x:(len(x),x))
 observed=set()
 for line in outputs['.tstat'].splitlines():
  fields=line.split()
  if not fields or not fields[0].isdigit():continue
  if len(fields)!=7:raise ValueError('split_statistics_shape')
  key=partitions[int(fields[0])];count=int(fields[1]);prob=float(fields[2])
  if key in observed or count!=split_counts[key] or abs(prob-count/posterior_samples)>1e-12:raise ValueError('posterior_split_count_mismatch')
  if not all(math.isfinite(float(x)) for x in fields[2:]):raise ValueError('split_statistics_nonfinite')
  observed.add(key)
 if observed!=set(split_counts):raise ValueError('posterior_split_coverage')
 return dict(sampled_trees=total_samples,posterior_trees=posterior_samples,independent_likelihood=True,independent_branch_prior=True,independent_posterior_moments=True,independent_split_counts=True,max_likelihood_error=max_error,taxa=ntax,sites=len(rows[0][1]))
