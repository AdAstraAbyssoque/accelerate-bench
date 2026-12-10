"""Private independent Transformers eager-attention generation reference."""
import numpy as np
import torch
from transformers import AutoTokenizer,AutoModelForCausalLM

class Reference:
 def __init__(self,root):
  torch.set_num_threads(1)
  self.tokenizer=AutoTokenizer.from_pretrained(root,local_files_only=True)
  self.model=AutoModelForCausalLM.from_pretrained(root,local_files_only=True,torch_dtype=torch.float32,attn_implementation='eager').eval()
  self.states=[]
  for layer in self.model.model.layers:layer.register_forward_hook(self._hook)
 def _hook(self,module,args,output):self.states.append(output[0].detach().numpy()[0].copy())
 def forward(self,ids,cache):
  self.states.clear()
  with torch.no_grad():out=self.model(torch.tensor([ids]),past_key_values=cache,use_cache=True)
  arrays=dict(logits=out.logits.numpy()[0].copy(),states=np.stack(self.states),cache=np.stack([np.stack([x.numpy()[0] for x in pair]) for pair in out.past_key_values]))
  return arrays,out.past_key_values
 def generate(self,case,stabilize_sampling=False):
  tokens=self.tokenizer.encode(case['prompt'],add_special_tokens=True);arrays,cache=self.forward(tokens,None);steps=[arrays];generated=[]
  for cursor,uniform in enumerate(case['uniforms']):
   scores=arrays['logits'][-1].astype(np.float64)/case['temperature'];weights=np.exp(scores-scores.max());weights/=weights.sum()
   if stabilize_sampling:
    from sampling_guard import stable_uniform
    uniform=stable_uniform(weights,uniform);case["uniforms"][cursor]=uniform
   # Independent scalar inverse-CDF sampling in ascending vocabulary order.
   cumulative=0.;token=len(weights)-1
   for index,probability in enumerate(weights):
    cumulative+=float(probability)
    if uniform<cumulative:token=index;break
   generated.append(token);arrays,cache=self.forward([token],cache);arrays.update(token=np.asarray(token,dtype=np.int64),probabilities=weights);steps.append(arrays)
  return steps,dict(prompt_tokens=tokens,generated_tokens=generated,decoded=self.tokenizer.decode(generated,skip_special_tokens=False,clean_up_tokenization_spaces=False),cursor=len(generated),total_cache_tokens=len(tokens)+len(generated),layers=30)
