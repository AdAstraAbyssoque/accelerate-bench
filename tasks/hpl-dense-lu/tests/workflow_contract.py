"""Independent dense-system generation and complete solution validation."""
import math
import random
import struct


def make_case(n,seed,pivoted=True):
    if n<128 or n>1536 or n%64:
        raise ValueError('unsupported_matrix_order')
    rng=random.Random(seed)
    exact=[rng.uniform(-1,1) for _ in range(n)]
    matrix=[]
    rhs=[]
    for i in range(n):
        row=[rng.uniform(-.5,.5) for _ in range(n)]
        # A strictly dominant diagonal gives a reproducible conditioning bound;
        # permuting complete rows forces nontrivial pivoting without singular
        # random draws. Every off-diagonal and RHS remains run-fresh.
        row[i]+=n
        matrix.append(row)
        rhs.append(math.fsum(a*x for a,x in zip(row,exact)))
    order=list(range(n))
    if pivoted:rng.shuffle(order)
    matrix=[matrix[i] for i in order];rhs=[rhs[i] for i in order]
    payload=struct.pack('<8sII',b'HPLIN001',n,1)
    payload+=b''.join(struct.pack('<'+str(n+1)+'d',*row,b) for row,b in zip(matrix,rhs))
    return payload,matrix,rhs,exact


def decode_output(payload,n):
    if len(payload)!=16+8*n:raise ValueError('solution_output_size_mismatch')
    if struct.unpack_from('<8sII',payload)!=(b'HPLOUT01',n,1):raise ValueError('solution_header_mismatch')
    values=struct.unpack_from('<'+str(n)+'d',payload,16)
    if any(not math.isfinite(v) for v in values):raise ValueError('nonfinite_solution')
    return values


def validate(values,matrix,rhs,exact):
    if len(values)!=len(exact):raise ValueError('solution_shape_mismatch')
    error=max(abs(a-b) for a,b in zip(values,exact))
    if error>1e-9:raise ValueError('complete_solution_mismatch')
    residual=max(abs(math.fsum(a*x for a,x in zip(row,values))-b) for row,b in zip(matrix,rhs))
    anorm=max(math.fsum(abs(a) for a in row) for row in matrix)
    scale=anorm*max(abs(x) for x in values)+max(abs(b) for b in rhs)
    if not scale>0 or not math.isfinite(residual) or residual/scale>1e-12:
        raise ValueError('independent_residual_failed')
    return {'max_solution_error':error,'relative_backward_error':residual/scale}


def hpl_dat(n,nb=64,p=1,q=2):
    return f'''HPL application workflow
University of Tennessee, Knoxville, Innovative Computing Laboratory
HPL.out
6
1
{n}
1
{nb}
0
1
{p}
{q}
16.0
1
2
1
4
1
2
1
2
1
1
1
1
2
64
0
0
1
8
'''
