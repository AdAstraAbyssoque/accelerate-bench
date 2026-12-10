"""Independent full-vector checks for the HPCG 27-point Dirichlet operator."""
import math
import random
import struct


def apply_operator(values, shape):
    nx, ny, nz = shape
    if len(values) != nx * ny * nz:
        raise ValueError('vector_shape_mismatch')
    result = [26.0 * value for value in values]
    # Each off-diagonal entry is -1; neighbors beyond the domain are absent.
    # This implementation does not import or invoke the submitted application.
    for z in range(nz):
        for y in range(ny):
            offset = (z * ny + y) * nx
            for x in range(nx):
                value = result[offset + x]
                for dz in (-1, 0, 1):
                    if not 0 <= z + dz < nz:
                        continue
                    for dy in (-1, 0, 1):
                        if not 0 <= y + dy < ny:
                            continue
                        other = ((z + dz) * ny + y + dy) * nx
                        for dx in (-1, 0, 1):
                            if (dx or dy or dz) and 0 <= x + dx < nx:
                                value -= values[other + x + dx]
                result[offset + x] = value
    return result


def make_case(shape, seed):
    if any(size < 16 or size > 64 or size % 8 for size in shape):
        raise ValueError('unsupported_grid')
    rng = random.Random(seed)
    count = math.prod(shape)
    exact = [[rng.uniform(-1, 1) for _ in range(count)] for _ in range(2)]
    rhs = [apply_operator(values, shape) for values in exact]
    payload = struct.pack('<8s4I', b'HPCGIN01', *shape, 2)
    payload += b''.join(struct.pack('<' + str(count) + 'd', *values) for values in rhs)
    return payload, exact, rhs


def decode_output(payload, shape):
    count = math.prod(shape)
    if len(payload) != 24 + 2 * count * 8:
        raise ValueError('solution_output_size_mismatch')
    if struct.unpack_from('<8s4I', payload) != (b'HPCGOUT1', *shape, 2):
        raise ValueError('solution_header_mismatch')
    values = [struct.unpack_from('<' + str(count) + 'd', payload, 24 + index * count * 8)
              for index in range(2)]
    if any(not math.isfinite(value) for row in values for value in row):
        raise ValueError('nonfinite_solution')
    return values


def validate(values, exact, rhs, shape):
    if len(values) != 2:
        raise ValueError('right_hand_side_count')
    diagnostics = []
    for observed, target, right in zip(values, exact, rhs, strict=True):
        if len(observed) != len(target):
            raise ValueError('solution_shape_mismatch')
        error = max(abs(value - expected) for value, expected in zip(observed, target, strict=True))
        if error > 1e-8:
            raise ValueError('complete_solution_mismatch')
        product = apply_operator(observed, shape)
        residual = math.sqrt(math.fsum((value - b)**2 for value, b in zip(product, right, strict=True)))
        norm = math.sqrt(math.fsum(b*b for b in right))
        if not 0 < norm or not math.isfinite(residual) or residual / norm > 1e-9:
            raise ValueError('independent_residual_failed')
        diagnostics.append({'max_solution_error': error, 'relative_residual': residual/norm})
    return diagnostics
