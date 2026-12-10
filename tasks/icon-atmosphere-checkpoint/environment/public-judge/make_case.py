"""Prepare a complete upstream ICON atmosphere pilot; runtime remains unverified.

Namelists follow ICON 2024.10 run/exp.atm_tracer_Hadley_R2B4,
run/exp.nh35_tri_jws_validate and run/exec.iconrun. This creates inputs
only; the native executable and its whole NetCDF/checkpoint output are required.
"""
import argparse
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path


def prepare(output, grid, family, restart=False, stop_minutes=30, *, stop_seconds=None,
            checkpoint_seconds=900, output_seconds=150):
    stop_seconds = stop_seconds if stop_seconds is not None else stop_minutes * 60
    if min(stop_seconds, checkpoint_seconds, output_seconds) <= 0 or any(
        value % 150 for value in (stop_seconds, checkpoint_seconds, output_seconds)
    ):
        raise ValueError('pilot intervals must be positive whole native timesteps')
    stop_date = (datetime(2008, 9, 1) + timedelta(seconds=stop_seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(grid, output / 'grid.nc')
    (output / 'icon_master.namelist').write_text(f"""&master_nml
 lrestart = {'.true.' if restart else '.false.'}
 read_restart_namelists = .false.
/
&master_time_control_nml
 calendar = 'proleptic gregorian'
 experimentStartDate = '2008-09-01T00:00:00Z'
 experimentStopDate = '{stop_date}'
 restartTimeIntval = 'PT{checkpoint_seconds}S'
 checkpointTimeIntval = 'PT{checkpoint_seconds}S'
/
&time_nml
 is_relative_time = .false.
/
&master_model_nml
 model_name = 'ATMO'
 model_namelist_filename = 'NAMELIST_atm'
 model_type = 1
 model_min_rank = 0
 model_max_rank = 1
 model_inc_rank = 1
/
""")
    hadley = family == 'hadley'
    physics = """&nh_testcase_nml
 nh_test_name = 'dcmip_pa_12'
 lcoupled_rho = .false.
 layer_thickness = 400.
 n_flat_level = 5
/
&nonhydrostatic_nml
 itime_scheme = 1
 ndyn_substeps = 1
 ivctype = 1
 vwind_offctr = 0.
/
&transport_nml
 ihadv_tracer = 20
 ivadv_tracer = 3
 itype_vlimit = 1
 itype_hlimit = 3
 beta_fct = 1.
/
""" if hadley else """&nh_testcase_nml
 nh_test_name = 'jabw'
 jw_up = 1.
 jw_u0 = 35.
 jw_temp0 = 288.
/
&nonhydrostatic_nml
 iadv_rhotheta = 2
 igradp_method = 2
/
"""
    fields = "'u','v','w','Q1','temp','pres','rho','z_ifc','z_mc'" if hadley else "'u','v','w','temp','pres','rho','theta_v','vn','z_ifc','z_mc','pres_sfc'"
    (output / 'NAMELIST_atm').write_text(f"""&parallel_nml
 nproma = 16
 p_test_run = .false.
 l_test_openmp = .false.
 l_log_checks = .false.
 num_io_procs = 0
 num_restart_procs = 0
/
&grid_nml
 dynamics_grid_filename = 'grid.nc'
 grid_rescale_factor = 1.
/
&run_nml
 num_lev = {30 if hadley else 35}
 dtime = 150.
 ltestcase = .true.
 ldynamics = {'.false.' if hadley else '.true.'}
 ltransport = {'.true.' if hadley else '.false.'}
 ntracer = 1
 iforcing = 0
 msg_level = 12
 ltimer = .true.
 timers_level = 10
 output = 'nml'
/
&dynamics_nml
 iequations = 3
 divavg_cntrwgt = 0.5
 lcoriolis = {'.false.' if hadley else '.true.'}
/
{physics}&diffusion_nml
 hdiff_order = 5
 hdiff_efdt_ratio = {1. if hadley else 10.}
{" hdiff_min_efdt_ratio = 1." if hadley else ""}
 lhdiff_vn = .true.
 lhdiff_temp = .false.
 hdiff_tv_ratio = 1.
/
&initicon_nml
 pinit_seed = 0
 pinit_amplitude = 0.
/
&io_nml
 lnetcdf_flt64_output = .true.
/
&output_nml
 filetype = 4
 dom = -1
 output_time_unit = 1
 output_bounds = 0.,{float(stop_seconds)},{float(output_seconds)}
 steps_per_file = 1
 include_last = .true.
 remap = 0
 output_filename = 'native'
 filename_format = '<output_filename>_<levtype_l>_<datetime2>'
 output_grid = .true.
 ml_varlist = {fields}
/
""")
    (output / 'pilot-input.json').write_text(json.dumps(dict(
        family=family, grid=grid.name, ranks=2, timestep_seconds=150,
        stop_seconds=stop_seconds, checkpoint_seconds=checkpoint_seconds,
        output_seconds=output_seconds,
        original_vertical_levels=30 if hadley else 35,
        status='prepared_runtime_unverified',
        reference_scripts=['run/exp.atm_tracer_Hadley_R2B4',
                           'run/exp.nh35_tri_jws_validate', 'run/exec.iconrun'],
    ), indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--grid', type=Path, required=True)
    parser.add_argument('--family', choices=['hadley', 'jabw'], required=True)
    parser.add_argument('--restart', action='store_true')
    parser.add_argument('--stop-minutes', type=int, choices=[15, 30], default=30)
    args = parser.parse_args()
    prepare(args.output, args.grid, args.family, args.restart, args.stop_minutes)
