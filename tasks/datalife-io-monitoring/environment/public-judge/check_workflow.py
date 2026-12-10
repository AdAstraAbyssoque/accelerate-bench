"""Independent complete data and I/O observation checks for the scientific DAG."""
from collections import Counter
import json
import os
import stat
import math
from pathlib import Path

BLOCK=4096


def expected(recipe):
    n,seed=recipe['blocks'],recipe['seed']
    raw=[bytes((seed+17*k+29*j+(k^j))%256 for j in range(BLOCK)) for k in range(n)]
    filtered=[bytes((v*3+7)%256 for v in row) for row in raw]
    sampled=[bytes(v^0xa5 for v in raw[n-1-2*k]) for k in range(n//2)]
    joined=[bytes((a+b)%256 for a,b in zip(filtered[k],sampled[k//2])) for k in range(n)]
    data=dict(raw=b''.join(raw),filtered=b''.join(filtered),sampled=b''.join(sampled),joined=b''.join(joined))
    ops={'generate':{'raw':{'w':list(range(n))}},
         'filter':{'raw':{'r':list(range(n))},'filtered':{'w':list(range(n))}},
         'sample':{'raw':{'r':[n-1-2*k for k in range(n//2)]},'sampled':{'w':list(range(n//2))}},
         'join':{'filtered':{'r':list(range(n))},'sampled':{'r':[k//2 for k in range(n)]},'joined':{'w':list(range(n))}}}
    return data,ops


def bounded_tree(root):
    if not stat.S_ISDIR(root.lstat().st_mode):raise ValueError('output_root_invalid')
    count=total=0
    for current,dirs,files in os.walk(root,followlinks=False):
        for name in dirs:
            if not stat.S_ISDIR((Path(current)/name).lstat().st_mode):raise ValueError('output_directory_invalid')
        for name in files:
            p=Path(current)/name;info=p.lstat();count+=1;total+=info.st_size
            if not stat.S_ISREG(info.st_mode) or info.st_size>32*1024**2 or total>96*1024**2 or count>128:raise ValueError('output_file_limits')


def check(root,recipe):
    bounded_tree(root)
    data,ops=expected(recipe);values=0;expected_edges=[]
    for name,value in data.items():
        if (root/(name+'.datalifetest')).read_bytes()!=value:raise ValueError('complete_data_mismatch:'+name)
        values+=len(value)
    for stage,files in ops.items():
        for name,directions in files.items():
            for direction in ['r','w']:
                sequence=directions.get(direction,[]);counts=Counter(sequence)
                p=root/'stats'/stage/(name+'.datalifetest_'+direction+'_stat')
                rows=[tuple(map(int,row.split())) for row in p.read_text().splitlines()[1:]]
                target=[(block,counts[block],BLOCK) for block in sorted(counts)]
                if rows!=target:raise ValueError('complete_block_stats_mismatch:'+str(p))
                trace=root/'stats'/stage/(name+'.datalifetest_'+direction+'_trace_stat')
                if list(map(int,trace.read_text().split()))!=sequence:raise ValueError('ordered_access_trace_mismatch')
                if sequence:
                    edge=[stage,name+'.datalifetest'] if direction=='w' else [name+'.datalifetest',stage]
                    expected_edges.append(edge+[len(sequence)*BLOCK])
    analysis=json.loads((root/'analysis.json').read_text())
    if set(analysis)!={'nodes','edges','critical_path','caterpillar_nodes','caterpillar_edges','ranking'}:raise ValueError('analysis_schema')
    nodes=sorted(set(x for edge in expected_edges for x in edge[:2]))
    critical=['generate','raw.datalifetest','filter','filtered.datalifetest','join','joined.datalifetest']
    if analysis['nodes']!=nodes or analysis['critical_path']!=critical:raise ValueError('full_graph_path_mismatch')
    tree=[e for e in expected_edges if e[0] in critical or e[1] in critical]
    if analysis['caterpillar_nodes']!=nodes or analysis['caterpillar_edges']!=sorted(tree):raise ValueError('caterpillar_mismatch')
    ranks=analysis['ranking']
    if len(ranks)!=len(expected_edges):raise ValueError('ranking_shape')
    observed=[]
    for row in ranks:
        if set(row)!={'node (edge)','value (byte)'}:raise ValueError('ranking_schema')
        pair=row['node (edge)'];value=row['value (byte)']
        if type(value) not in {int,float} or not math.isfinite(value) or value<=0 or not isinstance(pair,list) or len(pair)!=2:raise ValueError('ranking_value')
        observed.append(pair+[value])
    if sorted(observed)!=sorted(expected_edges) or [e[2] for e in observed]!=sorted([e[2] for e in expected_edges],reverse=True):raise ValueError('ranking_mismatch')
    if analysis['edges']!=sorted(expected_edges):raise ValueError('dataflow_graph_mismatch')
    return dict(correct=True,data_bytes=values,io_edges=len(expected_edges),analysis=analysis)
