"""Generate complete inverse-imaging observations; independent dense Fourier gold."""
import secrets
import numpy as np

def recipes(private):
 rows=[dict(n1=16,n2=16,m=1536,bins=8,regularization=.03,seed=891),dict(n1=24,n2=24,m=3456,bins=13,regularization=.05,seed=1773)]
 if private:
  rows += [dict(n1=32,n2=32,m=6144,bins=17,regularization=.035+secrets.randbelow(1000000)/1e8,seed=secrets.randbits(63)),dict(n1=40,n2=40,m=9600,bins=19,regularization=.06+secrets.randbelow(1000000)/1e8,seed=secrets.randbits(63))]
 return rows

def prepare(path,r):
 rng=np.random.Generator(np.random.PCG64(r['seed']));n1,n2,m=r['n1'],r['n2'],r['m'];n=n1*n2
 coords=rng.uniform(-np.pi,np.pi,(m,2));coords+=2*np.pi*rng.integers(-1,2,(m,2))
 kx=np.tile(np.arange(n1)-n1//2,n2);ky=np.repeat(np.arange(n2)-n2//2,n1)
 matrix=np.exp(-1j*(coords[:,0,None]*kx+coords[:,1,None]*ky));phantom=np.zeros(n,dtype=np.complex128)
 indices=rng.choice(n,24,replace=False);phantom[indices]=rng.normal(0,1,24)+1j*rng.normal(0,1,24)
 measured=matrix@phantom+(rng.normal(0,1,m)+1j*rng.normal(0,1,m))*1e-4
 (path/'params.txt').write_text(f"{n1} {n2} {m} {r['bins']} {r['regularization']:.17g} 64 1e-9\n")
 coords.astype('<f8').tofile(path/'coordinates.bin');measured.astype('<c16').tofile(path/'measurements.bin')
 rhs=matrix.conj().T@measured/m;image=np.zeros(n,dtype=np.complex128);residual=rhs.copy();direction=rhs.copy();rho=float(np.vdot(residual,residual).real);initial=rho;states=[];history=[];lam=r['regularization']
 for step in range(64):
  if rho<=initial*1e-18:break
  normal=matrix.conj().T@(matrix@direction)/m+lam*direction;alpha=rho/float(np.vdot(direction,normal).real);image+=alpha*direction;residual-=alpha*normal
  nxt=float(np.vdot(residual,residual).real);beta=nxt/rho;direction=residual+beta*direction;pred=matrix@image;error=float(np.vdot(pred-measured,pred-measured).real/m)
  states.append(image.copy());history.append([step+1,nxt,alpha,beta,error,error+lam*float(np.vdot(image,image).real)]);rho=nxt
 unit=coords*(0.15915494309189533576888376337251436203445964574046)+.5;unit-=np.floor(unit);bins=np.minimum((unit*r['bins']).astype(np.uint64),r['bins']-1);linear=bins[:,0]+r['bins']*bins[:,1]
 perm=np.argsort(linear,kind='stable').astype('<u8');offsets=np.concatenate(([0],np.cumsum(np.bincount(linear.astype(int),minlength=r['bins']**2)))).astype('<u8')
 return dict(matrix=matrix,coordinates=coords,measured=measured,phantom=phantom,rhs=rhs,image=image,predictions=matrix@image,residual=residual,iterates=np.array(states),history=np.array(history),permutation=perm,offsets=offsets)
