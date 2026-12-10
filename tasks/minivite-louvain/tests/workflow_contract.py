"""Fresh graph construction and independent complete partition checks."""
import math
import random
import struct

def make_graph(n, seed, communities=16):
    if not 128 <= n <= 65536 or n % communities:
        raise ValueError('graph_shape_rejected')
    rng = random.Random(seed)
    labels = list(range(n))
    rng.shuffle(labels)
    edges = [dict() for _ in range(n)]
    width = n // communities
    def add(a, b, weight):
        if a != b:
            edges[a][b] = weight
            edges[b][a] = weight
    # A connected weighted graph with nontrivial planted local communities,
    # random cross-community links and shuffled global vertex identities.
    for i in range(n):
        add(labels[i], labels[(i + 1) % n], 1)
        start = (i // width) * width
        for _ in range(12):
            add(labels[i], labels[start + rng.randrange(width)], rng.randrange(2, 9))
        for _ in range(2):
            add(labels[i], labels[rng.randrange(n)], 1)
    offsets = [0]
    for neighbors in edges:
        offsets.append(offsets[-1] + len(neighbors))
    payload = struct.pack('<qq', n, offsets[-1])
    payload += struct.pack('<' + str(n + 1) + 'q', *offsets)
    payload += b''.join(struct.pack('<qd', j, weight)
                        for row in edges for j, weight in sorted(row.items()))
    return payload, edges

def decode_output(payload, n):
    frame_size = 8 + 16 * n
    if len(payload) < 16 + frame_size or (len(payload) - 16) % frame_size:
        raise ValueError('partition_output_size_mismatch')
    if struct.unpack_from('<8sQ', payload) != (b'MVPART01', n):
        raise ValueError('partition_header_mismatch')
    frames = []
    for offset in range(16, len(payload), frame_size):
        step = struct.unpack_from('<Q', payload, offset)[0]
        if step != len(frames) + 1 or step > 128:
            raise ValueError('partition_iteration_mismatch')
        current = struct.unpack_from('<' + str(n) + 'q', payload, offset + 8)
        target = struct.unpack_from('<' + str(n) + 'q', payload, offset + 8 + 8 * n)
        if any(x < 0 or x >= n for x in current + target):
            raise ValueError('partition_membership_out_of_range')
        frames.append((current, target))
    return frames

def modularity(edges, partition):
    degrees = [sum(row.values()) for row in edges]
    total = sum(degrees)
    communities = {}
    inside = 0
    for i, row in enumerate(edges):
        label = partition[i]
        communities[label] = communities.get(label, 0) + degrees[i]
        inside += sum(w for j, w in row.items() if partition[j] == label)
    return inside / total - math.fsum((v / total)**2 for v in communities.values())

def canonical(partition):
    labels = {}
    return tuple(labels.setdefault(v, len(labels)) for v in partition)

def validate(frames, edges, reference=None):
    n = len(edges)
    if frames[0][0] != tuple(range(n)):
        raise ValueError('initial_partition_mismatch')
    for previous, current in zip(frames, frames[1:]):
        if previous[1] != current[0]:
            raise ValueError('partition_transition_mismatch')
    final = frames[-1][0]
    score = modularity(edges, final)
    # miniVite executes one Louvain phase, not multi-phase graph coarsening.
    # Require a nontrivial improvement over singleton initialization; complete
    # reference history below defines the exact upstream phase semantics.
    initial_score = modularity(edges, frames[0][0])
    if not math.isfinite(score) or score <= max(0.0, initial_score + 1e-6):
        raise ValueError('independent_modularity_failed')
    if reference is not None:
        if len(frames) != len(reference):
            raise ValueError('complete_history_mismatch')
        for left, right in zip(frames, reference):
            if any(canonical(a) != canonical(b) for a, b in zip(left, right)):
                raise ValueError('complete_partition_mismatch')
    return dict(vertices=n, directed_edges=sum(map(len, edges)), iterations=len(frames),
                communities=len(set(final)), independently_computed_modularity=score)
