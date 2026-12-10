"""Full30-layer SmolLM2 forward path with an editable paged attention operation."""
import json,struct
from pathlib import Path
import numpy as np
from solver import solve_case

def load_weights(path):
 with Path(path).open('rb') as f:
  count=struct.unpack('<Q',f.read(8))[0]
  if count>10*1024**2:raise ValueError('weight header size')
  header=json.loads(f.read(count));offset=8+count;result={}
  for name,entry in header.items():
   if name=='__metadata__':continue
   if entry['dtype']!='BF16':raise ValueError('weight precision')
   begin,end=entry['data_offsets'];shape=tuple(entry['shape']);elements=int(np.prod(shape))
   if end-begin!=elements*2:raise ValueError('weight shape')
   f.seek(offset+begin);raw=f.read(end-begin)
   if len(raw)!=end-begin:raise ValueError('truncated weights')
   result[name]=(np.frombuffer(raw,dtype='<u2').astype(np.uint32)<<16).view(np.float32).reshape(shape)
 return result

def rms(x,w,epsilon):return (x/np.sqrt(np.mean(x*x,axis=-1,keepdims=True)+epsilon))*w

def paged_attention(query,key,value,positions,page_size,seed):
 # Cache pages contain explicit unused tail rows, masked by each query's actual
 # logical position. Physical order is deterministic for this input and stage.
 length=len(key);pages=(length+page_size-1)//page_size;capacity=pages*page_size
 order=np.random.Generator(np.random.PCG64(seed+pages)).permutation(pages)
 pk=np.zeros((capacity,key.shape[1]),dtype=np.float32);pv=np.zeros_like(pk)
 for j in range(length):physical=int(order[j//page_size])*page_size+j%page_size;pk[physical]=key[j];pv[physical]=value[j]
 case=dict(query=query.tolist(),key=pk.tolist(),value=pv.tolist(),page_size=page_size,page_order=order.tolist(),scale=1/np.sqrt(query.shape[1]),causal=True,query_positions=positions.tolist())
 return np.asarray(solve_case(case)['output'],dtype=np.float32)

class Model:
 def __init__(self,root):
  root=Path(root);self.config=json.loads((root/'config.json').read_text());self.weights=load_weights(root/'model.safetensors');c=self.config
  self.layers=c['num_hidden_layers'];self.heads=c['num_attention_heads'];self.kvheads=c['num_key_value_heads'];self.hidden=c['hidden_size'];self.dim=self.hidden//self.heads;self.epsilon=c['rms_norm_eps'];self.theta=c['rope_theta']
  if (self.layers,self.heads,self.kvheads,self.hidden)!=(30,9,3,576):raise ValueError('model architecture')
 def forward(self,tokens,cache=None,page_size=8,page_seed=1):
  tokens=np.asarray(tokens,dtype=np.int64);length=len(tokens);weights=self.weights;offset=0 if cache is None else cache[0][0].shape[1]
  positions=np.arange(offset,offset+length);x=weights['model.embed_tokens.weight'][tokens].copy();new_cache=[];states=[]
  inverse=(1/self.theta**(np.arange(0,self.dim,2,dtype=np.float32)/self.dim)).astype(np.float32);freq=positions.astype(np.float32)[:,None]*inverse[None,:];freq=np.concatenate((freq,freq),axis=1);cos=np.cos(freq)[None,:,:];sin=np.sin(freq)[None,:,:]
  def rope(z):return z*cos+np.concatenate((-z[...,self.dim//2:],z[...,:self.dim//2]),axis=-1)*sin
  for layer in range(self.layers):
   prefix=f'model.layers.{layer}.';h=rms(x,weights[prefix+'input_layernorm.weight'],self.epsilon)
   q=(h@weights[prefix+'self_attn.q_proj.weight'].T).reshape(length,self.heads,self.dim).transpose(1,0,2)
   k=(h@weights[prefix+'self_attn.k_proj.weight'].T).reshape(length,self.kvheads,self.dim).transpose(1,0,2)
   v=(h@weights[prefix+'self_attn.v_proj.weight'].T).reshape(length,self.kvheads,self.dim).transpose(1,0,2);q=rope(q);k=rope(k)
   if cache is not None:k=np.concatenate((cache[layer][0],k),axis=1);v=np.concatenate((cache[layer][1],v),axis=1)
   new_cache.append((k,v));heads=[]
   for head in range(self.heads):
    kv=head//(self.heads//self.kvheads);heads.append(paged_attention(q[head],k[kv],v[kv],positions,page_size,page_seed+layer*1009))
   attended=np.stack(heads).transpose(1,0,2).reshape(length,self.hidden);x+=attended@weights[prefix+'self_attn.o_proj.weight'].T
   h=rms(x,weights[prefix+'post_attention_layernorm.weight'],self.epsilon);gate=h@weights[prefix+'mlp.gate_proj.weight'].T;up=h@weights[prefix+'mlp.up_proj.weight'].T;activation=gate/(1+np.exp(-np.clip(gate,-80,80)));x+=(activation*up)@weights[prefix+'mlp.down_proj.weight'].T;states.append(x.copy())
  h=rms(x,weights['model.norm.weight'],self.epsilon);logits=h@weights['model.embed_tokens.weight'].T
  return logits,new_cache,np.stack(states)
