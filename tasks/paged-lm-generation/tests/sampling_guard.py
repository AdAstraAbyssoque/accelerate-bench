"""Choose private sampling draws with stable exact token IDs under declared tolerances.

The runtime still uses its unchanged full-vocabulary inverse CDF. This conditions
test inputs only; it does not change the reference outputs or acceptance checks.
"""
import numpy as np

def stable_uniform(probabilities, uniform):
    p = np.asarray(probabilities, dtype=np.float64)
    if p.ndim != 1 or not np.isfinite(p).all() or (p < 0).any() or abs(float(p.sum()) - 1.) > 1e-8:
        raise ValueError('invalid_reference_probabilities')
    if not 0 <= uniform < 1:
        raise ValueError('invalid_sampling_draw')
    n = len(p)
    cumulative = np.concatenate(([0.], np.cumsum(p)))
    # check_generation.compare enforces both elementwise tolerance and relative
    # L2 <= 2e-5, plus total mass within 1e-8. Either prefix or suffix bounds a CDF.
    element_bounds = 3e-8 + 2e-4 * np.abs(p)
    prefix = np.concatenate(([0.], np.cumsum(element_bounds)))
    suffix = np.concatenate((np.cumsum(element_bounds[::-1])[::-1], [0.]))
    l2_bound = 2e-5 * float(np.linalg.norm(p))
    k = np.arange(n + 1, dtype=np.float64)
    bounds = np.minimum.reduce((prefix, suffix + 1e-8, np.sqrt(k) * l2_bound, np.sqrt(n-k) * l2_bound + 1e-8))
    # Small floating arithmetic cushion; production token tests remain exact.
    cushion = 1e-12
    lower = cumulative[:-1] + bounds[:-1] + cushion
    upper = cumulative[1:] - bounds[1:] - cushion
    token = min(int(np.searchsorted(cumulative[1:], uniform, side='right')), n-1)
    if lower[token] < uniform < upper[token]:
        return float(uniform)
    widths = np.maximum(upper - lower, 0.)
    total = float(widths.sum())
    if total <= 0:
        raise ValueError('no_stable_sampling_interval')
    # A deterministic transform of the fresh random draw into the union of
    # certified intervals. All logits/probabilities remain full-vocabulary.
    position = uniform * total
    ends = np.cumsum(widths)
    selected = min(int(np.searchsorted(ends, position, side='right')), n-1)
    start = 0. if selected == 0 else ends[selected-1]
    draw = lower[selected] + (position - start)
    draw = max(np.nextafter(lower[selected], upper[selected]), min(draw, np.nextafter(upper[selected], lower[selected])))
    if not lower[selected] < draw < upper[selected]:
        raise ValueError('stable_sampling_roundoff')
    return float(draw)
