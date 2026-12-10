"""Application output checks independent of candidate code and claimed metrics."""
import math
from trajectory import read_regular


def energy_rows(path,steps,dt,stride=10):
    rows=[]
    for line in read_regular(path,4*1024**2).decode('ascii').splitlines():
        if not line.strip() or line.lstrip().startswith(('#','@')):continue
        fields=line.split()
        if len(fields)!=6:raise ValueError('energy_field_count')
        row=tuple(float(x) for x in fields)
        if not all(math.isfinite(x) for x in row):raise ValueError('nonfinite_energy')
        rows.append(row)
    expected=[step*dt for step in range(0,steps+1,stride)]
    if len(rows)!=len(expected) or any(abs(row[0]-time)>1e-8 for row,time in zip(rows,expected,strict=True)):
        raise ValueError('energy_time_coverage')
    return rows


def compare_energy(actual,expected,absolute,relative):
    if len(actual)!=len(expected):raise ValueError('energy_time_coverage')
    maximum=0.0
    for observed,target in zip(actual,expected,strict=True):
        if abs(observed[0]-target[0])>1e-8:raise ValueError('energy_time_mismatch')
        for value,reference in zip(observed[1:],target[1:],strict=True):
            error=abs(value-reference);maximum=max(maximum,error)
            if error>absolute+relative*abs(reference):raise ValueError('energy_value_mismatch')
    return maximum


def gro_state(path, natoms, final_frame):
    """Validate the complete default-precision GRO final state against TRR.

    GRO's printed coordinates and velocities have fewer digits than TRR, so
    these thresholds are half of one output decimal unit, plus roundoff.
    The high-precision TRR comparison remains the scientific correctness gate.
    """
    lines = read_regular(path, 4 * 1024**2).decode('ascii').splitlines()
    if len(lines) != natoms + 3 or int(lines[1]) != natoms:
        raise ValueError('final_state_count_mismatch')
    identities = []
    for index, line in enumerate(lines[2:-1]):
        if len(line) < 68:
            raise ValueError('final_state_fields_missing')
        identity = (int(line[:5]), line[5:10].strip(), line[10:15].strip(), int(line[15:20]))
        if identity[3] != index + 1 or not identity[1] or not identity[2]:
            raise ValueError('final_state_identity_mismatch')
        values = tuple(float(line[start:start+8]) for start in range(20, 68, 8))
        if not all(math.isfinite(value) for value in values):
            raise ValueError('nonfinite_final_state')
        for axis in range(3):
            period = final_frame['box'][axis * 4]
            distance = abs((values[axis] - final_frame['x'][index * 3 + axis] + period / 2) % period - period / 2)
            if distance > .000501 or abs(values[axis+3] - final_frame['v'][index * 3 + axis]) > .0000501:
                raise ValueError('final_state_trajectory_mismatch')
        identities.append(identity)
    box = [float(value) for value in lines[-1].split()]
    if len(box) != 3 or any(not math.isfinite(value) or abs(value - final_frame['box'][axis*4]) > .00000501 for axis, value in enumerate(box)):
        raise ValueError('final_state_box_mismatch')
    return identities
