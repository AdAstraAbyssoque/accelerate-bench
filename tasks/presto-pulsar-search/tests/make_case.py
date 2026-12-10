"""Generated topocentric, already-dedispersed pulsar observations."""
import secrets
from pathlib import Path
import numpy as np

def recipes(private):
    rows=[dict(n=262144,dt=.0005,frequency=37.125,fdot=.0001,seed=47823,width=.04,amplitude=6.),dict(n=524288,dt=.00025,frequency=63.231,fdot=-.00013,seed=789122,width=.035,amplitude=6.5)]
    if private:
        u=lambda lo,hi:lo+(hi-lo)*secrets.randbits(53)/2**53
        for n,dt in [(524288,.00025),(1048576,.000125)]:
            rows.append(dict(n=n,dt=dt,frequency=u(25,85),fdot=u(-.00016,.00016),seed=secrets.randbits(63),width=u(.03,.05),amplitude=u(5,8)))
    return rows

def signal(recipe):
    t=np.arange(recipe['n'],dtype=np.float64)*recipe['dt'];phase=(recipe['frequency']*t+.5*recipe['fdot']*t*t)%1
    dist=((phase+.5)%1)-.5
    return (recipe['amplitude']*np.exp(-.5*(dist/recipe['width'])**2)+np.random.default_rng(recipe['seed']).normal(0,1,t.size)).astype('<f4')

def prepare(path,recipe):
    x=signal(recipe);x.tofile(path/'signal.dat')
    template=(Path(__file__).with_name('signal.inf.template')).read_text()
    (path/'signal.inf').write_text(template.replace('@SAMPLES@',str(recipe['n'])).replace('@DT@',format(recipe['dt'],'.17g')))
    return x
