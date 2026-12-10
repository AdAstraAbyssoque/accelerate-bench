"""Materialize bounded official Fluidity workflows from a root-owned source tree."""
from pathlib import Path
import shutil


def recipes(private):
    rows=[{'kind':'heat','finish':200.0},{'kind':'checkpoint','mesh_lc':0.03}]
    if private:rows += [{'kind':'heat','finish':160.0},{'kind':'checkpoint','mesh_lc':0.026}]
    return rows


def create(destination:Path,reference:Path,recipe:dict):
    kind=recipe['kind']
    name='heat_2d_dg' if kind=='heat' else 'lagrangian_detectors_checkpoint'
    source=reference/'tests'/name
    destination.mkdir(mode=0o700)
    if kind=='heat':
        for relative in ('Makefile','heat.flml','heat_2d_dg.xml','src/square.msh'):
            target=destination/relative;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source/relative,target)
        value=recipe['finish'];text=(destination/'heat.flml').read_text()
        old='<real_value rank="0">200</real_value>';new=f'<real_value rank="0">{value:g}</real_value>'
        if text.count(old)!=1:raise ValueError('heat_dump_period_contract')
        text=text.replace(old,new)
        old='<real_value rank="0">200.0</real_value>';new=f'<real_value rank="0">{value:.1f}</real_value>'
        if text.count(old)!=1:raise ValueError('heat_finish_time_contract')
        (destination/'heat.flml').write_text(text)
        shutil.copyfile(destination/'src/square.msh',destination/'square.msh')
    else:
        for relative in ('Makefile','Xvals.txt','Yvals.txt','lagrangian_detectors.flml',
                         'lagrangian_detectors_checkpoint.xml','square.geo'):
            shutil.copyfile(source/relative,destination/relative)
        text=(destination/'square.geo').read_text();old=',0.03};';new=f',{recipe["mesh_lc"]:.6f}}};'
        if text.count(old)!=1:raise ValueError('checkpoint_mesh_recipe_contract')
        (destination/'square.geo').write_text(text.replace(old,new))
    return destination
