"""Tokenize, prefill, decode through paged KV attention, checkpoint and resume."""
import argparse,json
from pathlib import Path
import numpy as np
from tokenizers import Tokenizer
from model import Model

def sample(logits,uniform,temperature):
 values=np.asarray(logits,dtype=np.float64)/temperature
 values-=values.max();probabilities=np.exp(values);probabilities/=probabilities.sum()
 token=min(int(np.searchsorted(np.cumsum(probabilities),uniform,side='right')),len(values)-1)
 return token,probabilities

def save_step(root,index,logits,cache,states,token=None,probabilities=None):
 data=dict(logits=logits,states=states,cache=np.stack([np.stack(pair) for pair in cache]))
 if token is not None:data.update(token=np.asarray(token,dtype=np.int64),probabilities=probabilities)
 np.savez(root/f'step-{index:03d}.npz',**data)

def run(args):
 case=json.loads(Path(args.input).read_text());out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
 model=Model(args.model);tokenizer=Tokenizer.from_file(str(Path(args.model)/'tokenizer.json'))
 if args.resume:
  with np.load(out/'checkpoint.npz',allow_pickle=False) as checkpoint:
   cache=[(pair[0].copy(),pair[1].copy()) for pair in checkpoint['cache']]
   logits=checkpoint['logits'].copy();tokens=checkpoint['tokens'].tolist();generated=checkpoint['generated'].tolist();cursor=int(checkpoint['cursor'])
 else:
  tokens=tokenizer.encode(case['prompt'],add_special_tokens=True).ids
  if not tokens:raise ValueError('empty tokenization')
  generated=[];cursor=0
  logits,cache,states=model.forward(tokens,page_size=case['page_size'],page_seed=case['page_seed'])
  save_step(out,0,logits,cache,states)
 end=min(args.until,len(case['uniforms']))
 if not cursor<=end:raise ValueError('checkpoint cursor')
 while cursor<end:
  token,probabilities=sample(logits[-1],case['uniforms'][cursor],case['temperature']);generated.append(token)
  logits,cache,states=model.forward([token],cache,page_size=case['page_size'],page_seed=case['page_seed'])
  cursor+=1;save_step(out,cursor,logits,cache,states,token,probabilities)
 np.savez(out/'checkpoint.npz',cache=np.stack([np.stack(pair) for pair in cache]),logits=logits,tokens=np.asarray(tokens,dtype=np.int64),generated=np.asarray(generated,dtype=np.int64),cursor=np.asarray(cursor,dtype=np.int64))
 (out/'generation.json').write_text(json.dumps(dict(prompt_tokens=tokens,generated_tokens=generated,decoded=tokenizer.decode(generated,skip_special_tokens=False),cursor=cursor,total_cache_tokens=int(cache[0][0].shape[1]),layers=len(cache)))+'\n')

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--input',required=True);parser.add_argument('--output',required=True);parser.add_argument('--until',type=int,required=True);parser.add_argument('--resume',action='store_true');run(parser.parse_args())
