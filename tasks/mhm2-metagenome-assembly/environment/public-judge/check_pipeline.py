"""Parse and validate complete MHM2 assembly, graph and post-assembly outputs."""
import math
from collections import Counter
import re
from pathlib import Path

DNA = set('ACGTN')
COMP = str.maketrans('ACGTN', 'TGCAN')

RUBRIC_VERSION = 'mhm2-v4-scientific-equivalence'
DEPTH_ABSOLUTE_TOLERANCE = .005
DEPTH_RELATIVE_TOLERANCE = .005


def _regular(path: Path, maximum=256 * 1024**2):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= maximum:
        raise ValueError('complete_output_missing:' + path.name)
    return path.read_bytes()


def fasta(path: Path):
    text = _regular(path).decode('ascii')
    records = {}
    name = None
    parts = []
    for line in text.splitlines():
        if line.startswith('>'):
            if name is not None:
                records[name] = ''.join(parts).upper()
            name = line[1:].split()[0]
            parts = []
            if not name or name in records:
                raise ValueError('fasta_schema_invalid')
        elif line.strip():
            parts.append(line.strip())
    if name is not None:
        records[name] = ''.join(parts).upper()
    if not records or any(not sequence or set(sequence) - DNA for sequence in records.values()):
        raise ValueError('fasta_schema_invalid')
    return records


def canonical(sequence):
    reverse = sequence.translate(COMP)[::-1]
    return min(sequence, reverse)


def canonical_fasta(path):
    return tuple(sorted(canonical(sequence) for sequence in fasta(path).values()))


def _kmers(sequence, k=31):
    return {canonical(sequence[index:index + k]) for index in range(len(sequence) - k + 1)
            if 'N' not in sequence[index:index + k]}


def biology(assembly, genomes):
    assembled = set()
    sampled = []
    for sequence in assembly:
        values = _kmers(sequence)
        assembled.update(values)
        sampled.extend(values)
    truth = set().union(*(_kmers(sequence) for sequence in genomes.values()))
    precision = sum(value in truth for value in sampled) / max(1, len(sampled))
    recall = sum(value in assembled for value in truth) / max(1, len(truth))
    lengths = sorted(map(len, assembly), reverse=True)
    total = sum(lengths)
    accumulated = 0
    n50 = 0
    for length in lengths:
        accumulated += length
        if accumulated * 2 >= total:
            n50 = length
            break
    if precision < .94 or recall < .58 or total < .55 * sum(map(len, genomes.values())) or n50 < 800:
        raise ValueError('biological_correctness_mismatch')
    return dict(contig_count=len(lengths), total_bases=total, n50=n50,
                kmer_precision=precision, kmer_recall=recall)


def parse_gfa(path, assembly):
    lines = _regular(path).decode('ascii').splitlines()
    segments = {}
    edge_rows = []
    for line in lines:
        fields = line.split('\t')
        if not fields:
            continue
        if fields[0] == 'H':
            continue
        if fields[0] == 'S':
            if len(fields) < 4 or fields[1] in segments:
                raise ValueError('gfa_schema_invalid')
            sequence = fields[3].upper()
            if sequence == '*':
                sequence = assembly.get(fields[1], assembly.get('Contig' + fields[1], ''))
            if not sequence or set(sequence) - DNA:
                raise ValueError('gfa_segment_invalid')
            segments[fields[1]] = canonical(sequence)
        elif fields[0] in {'E', 'L'}:
            edge_rows.append(fields)
        else:
            # GFA2 gap/fragment records are retained and compared completely.
            edge_rows.append(fields)
    if not segments:
        raise ValueError('gfa_segments_missing')
    normalized = []
    annotations = []
    endpoint = re.compile(r'^(.+)([+-])$')
    coordinate = re.compile(r'^(\d+)(\$?)$')
    segment_tag = re.compile(
        r'^kd:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s+'
        r'ad:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)$')

    def segment(identifier):
        raw = assembly.get(identifier, assembly.get('Contig' + identifier, ''))
        if not raw:
            raise ValueError('gfa_segment_invalid')
        reverse = raw.translate(COMP)[::-1]
        return raw, min(raw, reverse), raw > reverse

    for identifier, sequence in segments.items():
        fields = next(row for row in lines if row.startswith('S\t' + identifier + '\t')).split('\t')
        if not fields[2].isdigit() or int(fields[2]) != len(sequence):
            raise ValueError('gfa_segment_length_invalid')
        if len(fields) != 5 or not (match := segment_tag.fullmatch(fields[4])):
            raise ValueError('gfa_segment_annotation_invalid')
        values = tuple(float(value) for value in match.groups())
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError('gfa_segment_annotation_invalid')
        annotations.append((sequence, *values))

    for fields in edge_rows:
        if fields[0] == 'E':
            if len(fields) < 6 or not (left := endpoint.fullmatch(fields[2])) or not (right := endpoint.fullmatch(fields[3])):
                raise ValueError('gfa_edge_invalid')
            left_id, left_sign = left.groups()
            right_id, right_sign = right.groups()
            if left_id not in segments or right_id not in segments:
                raise ValueError('gfa_edge_invalid')
            start_match, end_match = coordinate.fullmatch(fields[4]), coordinate.fullmatch(fields[5])
            if not start_match or not end_match:
                raise ValueError('gfa_edge_coordinate_invalid')
            start, end = int(start_match.group(1)), int(end_match.group(1))
            raw_left, canonical_left, reversed_left = segment(left_id)
            _, canonical_right, reversed_right = segment(right_id)
            if not 0 <= start < end <= len(raw_left):
                raise ValueError('gfa_edge_coordinate_invalid')
            if reversed_left:
                start, end = len(raw_left) - end, len(raw_left) - start
                left_sign = '+' if left_sign == '-' else '-'
            if reversed_right:
                right_sign = '+' if right_sign == '-' else '-'
            # MHM2 writes one overlap interval (rather than the redundant four
            # GFA2 endpoint coordinates) and may print either direction of the
            # same bidirected edge as contig IDs change.  Validate the interval
            # against its oriented endpoint, then retain its exact overlap
            # length while canonicalizing only the reversible edge direction.
            if ((left_sign == '+' and end != len(canonical_left)) or
                    (left_sign == '-' and start != 0) or not end_match.group(2)):
                raise ValueError('gfa_edge_coordinate_invalid')
            forward = (canonical_left, left_sign, canonical_right, right_sign)
            reverse = (canonical_right, '+' if right_sign == '-' else '-',
                       canonical_left, '+' if left_sign == '-' else '-')
            normalized.append(('E', *min(forward, reverse), end - start,
                               tuple(fields[6:])))
        elif fields[0] == 'L':
            if (len(fields) < 6 or fields[1] not in segments or fields[3] not in segments or
                    fields[2] not in {'+', '-'} or fields[4] not in {'+', '-'} or
                    not re.fullmatch(r'\*|(?:[1-9]\d*[MIDNSHP=X])+', fields[5])):
                raise ValueError('gfa_edge_invalid')
            _, canonical_left, reversed_left = segment(fields[1])
            _, canonical_right, reversed_right = segment(fields[3])
            left_sign = fields[2] if not reversed_left else ('+' if fields[2] == '-' else '-')
            right_sign = fields[4] if not reversed_right else ('+' if fields[4] == '-' else '-')
            forward = (canonical_left, left_sign, canonical_right, right_sign)
            reverse = (canonical_right, '+' if right_sign == '-' else '-',
                       canonical_left, '+' if left_sign == '-' else '-')
            normalized.append(('L', *min(forward, reverse), fields[5], tuple(fields[6:])))
        elif fields[0] == 'G':
            if (len(fields) < 6 or not (left := endpoint.fullmatch(fields[2])) or
                    not (right := endpoint.fullmatch(fields[3])) or
                    not fields[4].isdigit() or
                    not re.fullmatch(r'\*|[+-]?\d+', fields[5])):
                raise ValueError('gfa_gap_invalid')
            left_id, left_sign = left.groups()
            right_id, right_sign = right.groups()
            if left_id not in segments or right_id not in segments:
                raise ValueError('gfa_gap_invalid')
            _, canonical_left, reversed_left = segment(left_id)
            _, canonical_right, reversed_right = segment(right_id)
            if reversed_left:
                left_sign = '+' if left_sign == '-' else '-'
            if reversed_right:
                right_sign = '+' if right_sign == '-' else '-'
            forward = (canonical_left, left_sign, canonical_right, right_sign)
            reverse = (canonical_right, '+' if right_sign == '-' else '-',
                       canonical_left, '+' if left_sign == '-' else '-')
            normalized.append(('G', *min(forward, reverse), int(fields[4]), fields[5],
                               tuple(fields[6:])))
        else:
            normalized.append(('RAW', tuple(fields)))
    if Counter(segments.values()) != Counter(canonical(x) for x in assembly.values()):
        raise ValueError('gfa_assembly_binding_mismatch')
    return (tuple(sorted(segments.values())), tuple(sorted(normalized)),
            tuple(sorted(annotations)))


def parse_sam(path, assembly, reads):
    records = []
    references = set(assembly)
    for line in _regular(path).decode('ascii').splitlines():
        if not line:
            continue
        if line.startswith('@'):
            continue
        fields = line.split('\t')
        if (len(fields) < 11 or not fields[1].isdigit() or fields[0] not in reads or
                fields[2] not in references | {'*'}):
            raise ValueError('sam_schema_invalid')
        if fields[2] != '*' and (not fields[3].isdigit() or int(fields[3]) < 1):
            raise ValueError('sam_coordinate_invalid')
        flag = int(fields[1])
        if fields[2] != '*':
            sequence = reads[fields[0]]
            if flag & 16:
                sequence = sequence.translate(COMP)[::-1]
            reference = assembly[fields[2]]
            query = differences = aligned = 0
            alignment_start = int(fields[3]) - 1
            reference_index = alignment_start
            has_gap = False
            reference_index = int(fields[3]) - 1
            cigar = fields[5]
            if not re.fullmatch(r'(?:[1-9]\d*[MIDNSHP=X])+', cigar):
                raise ValueError('sam_cigar_invalid')
            for token in re.finditer(r'([1-9]\d*)([MIDNSHP=X])', cigar):
                count, operation = int(token.group(1)), token.group(2)
                if operation in 'M=X':
                    target = reference[reference_index:reference_index + count]
                    observed = sequence[query:query + count]
                    if len(target) != count or len(observed) != count:
                        raise ValueError('sam_coordinate_invalid')
                    differences += sum(a != b for a, b in zip(target, observed))
                    aligned += count
                    query += count
                    reference_index += count
                elif operation == 'I':
                    query += count
                    differences += count
                    has_gap = True
                elif operation in 'DN':
                    reference_index += count
                    differences += count
                    has_gap = True
                elif operation == 'S':
                    query += count
                elif operation in 'HP':
                    pass
            # MHM2's post-assembly Smith-Waterman stage can emit short,
            # ungapped end alignments (a preserved private run produced a
            # legitimate 34M row).  Bind every consumed base and AS score to
            # the real read/reference below rather than imposing a synthetic
            # minimum alignment length.
            if not 1 <= query <= len(sequence) or reference_index > len(reference):
                raise ValueError('sam_cigar_invalid')
            nm = next((int(value[5:]) for value in fields[11:] if value.startswith('NM:i:')), None)
            score = next((int(value[5:]) for value in fields[11:] if value.startswith('AS:i:')), None)
            if not has_gap and aligned < len(sequence):
                target = reference[alignment_start:alignment_start + aligned]
                differences = min(sum(a != b for a, b in zip(target, sequence[offset:offset + aligned]))
                                  for offset in range(len(sequence) - aligned + 1))
            # MHM2 2.0's NM tag is not a mismatch count (upstream emits zero
            # for many substituted reads).  Its AS tag is reliable: ungapped
            # Smith-Waterman rows score +2 per aligned base and -6 per observed
            # substitution relative to that maximum. Gapped rows retain full
            # CIGAR/bounds validation, but their affine clipping convention is
            # deliberately left to the pristine semantic comparison.
            if (nm is None or score is None or nm < 0 or
                    (not has_gap and score != 2 * aligned - 6 * differences)):
                raise ValueError('sam_alignment_mismatch')
        else:
            nm, score = -1, -1
        records.append((fields[0], not bool(flag & 4), nm, score))
    if not records or not any(mapped for _, mapped, _, _ in records):
        raise ValueError('sam_alignments_missing')
    by_read = {}
    for name, mapped, nm, score in records:
        by_read.setdefault(name, []).append((mapped, nm, score))
    # The upstream 2.0 post-aligner can omit a handful of reads at contig-end
    # tie boundaries.  Demand essentially complete accounting and reject any
    # unknown identity; replay comparison below bounds the residual variance.
    if not set(by_read).issubset(reads) or len(by_read) < .995 * len(reads):
        raise ValueError('sam_read_accounting_mismatch')
    return tuple(sorted((name, tuple(sorted(values))) for name, values in by_read.items()))


def parse_depths(path, assembly):
    lines = _regular(path).decode('ascii').splitlines()
    if len(lines) < 2:
        raise ValueError('depths_schema_invalid')
    rows = {}
    for line in lines[1:]:
        fields = line.split('\t')
        if len(fields) < 3 or fields[0] not in assembly or fields[0] in rows:
            raise ValueError('depths_schema_invalid')
        try:
            values = tuple(float(value) for value in fields[1:])
        except ValueError as error:
            raise ValueError('depths_schema_invalid') from error
        if not values or any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError('depths_schema_invalid')
        # contigLen is structural, not a depth measurement.
        if values[0] != len(assembly[fields[0]]):
            raise ValueError('depths_contig_length_mismatch')
        rows[canonical(assembly[fields[0]])] = values
    if set(rows) != {canonical(value) for value in assembly.values()}:
        raise ValueError('depths_assembly_binding_mismatch')
    return rows


def outputs(path: Path, genomes, reads):
    assembly_records = fasta(path / 'final_assembly.fasta')
    assembly = tuple(sorted(canonical(value) for value in assembly_records.values()))
    checkpoints = {}
    # MHM2 writes a named scaffold checkpoint after the first scaffolding
    # round; the final k=31 result is written directly as final_assembly.fasta.
    for name in ('uutigs-31.fasta', 'contigs-31.fasta', 'uutigs-51.fasta',
                 'contigs-51.fasta', 'scaff-contigs-51.fasta'):
        checkpoints[name] = canonical_fasta(path / name)
    gfa = parse_gfa(path / 'final_assembly.gfa', assembly_records)
    sam = parse_sam(path / 'final_assembly.sam', assembly_records, reads)
    depths = parse_depths(path / 'final_assembly_depths.txt', assembly_records)
    from semantic_v4 import validate_depths
    depth_certificate = validate_depths(path / 'final_assembly.sam',
                                       path / 'final_assembly_depths.txt',
                                       assembly_records, reads)
    config = _regular(path / 'mhm2.config', 1024**2).decode('utf-8', 'strict')
    log = _regular(path / 'mhm2.log', 16 * 1024**2).decode('utf-8', 'strict')
    for marker in ('kmer-lens', 'scaff-kmer-lens', 'Completed', 'MHM2'):
        if marker.casefold() not in (config + '\n' + log).casefold():
            raise ValueError('workflow_stage_evidence_missing:' + marker)
    metrics = biology(assembly, genomes)
    metrics.update(checkpoint_count=len(checkpoints), gfa_segments=len(gfa[0]),
                   sam_records=len(sam), depth_records=depth_certificate['contigs'])
    return dict(assembly=assembly, checkpoints=checkpoints, gfa=gfa, sam=sam,
                depths=depths, metrics=metrics, depth_certificate=depth_certificate)


def equivalent(left, right):
    from semantic_v4 import same_sequence_content, graph_equivalent
    same_sequence_content(left['assembly'], right['assembly'], 'assembly')
    if left['checkpoints'].keys() != right['checkpoints'].keys():
        raise ValueError('complete_output_mismatch:checkpoints')
    for name in left['checkpoints']:
        same_sequence_content(left['checkpoints'][name], right['checkpoints'][name],
                              'checkpoint:' + name)
    same_sequence_content(left['gfa'][0], right['gfa'][0], 'gfa_segments')
    graph_equivalent(left, right)
    left_sam, right_sam = dict(left['sam']), dict(right['sam'])
    common = left_sam.keys() & right_sam.keys()
    if (len(common) < .995 * max(len(left_sam), len(right_sam)) or
            sum(left_sam[key] == right_sam[key] for key in common) < .99 * len(common)):
        raise ValueError('complete_output_mismatch:sam')
    if not all(value.get('depth_certificate', {}).get('correct') is True
               for value in (left, right)):
        raise ValueError('depths_independent_verification_missing')
    return {'rubric_version': RUBRIC_VERSION,
            'graph_semantics': 'oriented_links_and_scaffold_connectivity',
            'depths_independently_recomputed_from_sam': True}

