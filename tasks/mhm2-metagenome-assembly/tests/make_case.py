"""Generate reproducible paired-end metagenome-like assembly inputs."""
import random
import secrets
import math
from pathlib import Path

DNA = 'ACGT'
COMP = str.maketrans('ACGT', 'TGCA')
MINOR_FRACTION = .32
MIN_MINOR_COVERAGE = 18.0


def _recipe(name, seed, genome_bases, read_bases, insert):
    """Choose enough pairs to cover the less abundant strain at least 18x."""
    minor_bases = genome_bases * 2 // 3
    pairs = math.ceil(MIN_MINOR_COVERAGE * minor_bases /
                      (2 * read_bases * MINOR_FRACTION))
    return dict(name=name, seed=seed, genome_bases=genome_bases, pairs=pairs,
                read_bases=read_bases, insert=insert,
                minor_fraction=MINOR_FRACTION,
                minimum_minor_coverage=MIN_MINOR_COVERAGE)


def recipes(private):
    public = [
        _recipe('public-community-1', 17041, 36000, 150, 400),
        _recipe('public-community-2', 93217, 44000, 150, 420),
    ]
    if not private:
        return public
    return public + [
        _recipe('private-community-1', secrets.randbits(63), 52000, 150, 400),
        _recipe('private-community-2', secrets.randbits(63), 62000, 150, 440),
    ]


def _mutate(sequence, rng, rate):
    chars = list(sequence)
    for index, base in enumerate(chars):
        if rng.random() < rate:
            chars[index] = rng.choice(DNA.replace(base, ''))
    return ''.join(chars)


def prepare(root: Path, recipe):
    rng = random.Random(recipe['seed'])
    # Two genomes at different abundance make this a coassembly rather than a
    # single-contig copy exercise.  The second genome carries two homologous
    # but distinguishable blocks: exact multi-locus repeats create upstream
    # graph tie modes whose selected edges depend on parallel scheduling.
    major = ''.join(rng.choice(DNA) for _ in range(recipe['genome_bases']))
    motif = ''.join(rng.choice(DNA) for _ in range(600))
    first_block = _mutate(motif, rng, .02)
    second_block = _mutate(motif, rng, .02)
    minor_core = ''.join(rng.choice(DNA) for _ in range(
        recipe['genome_bases'] * 2 // 3 - len(first_block) - len(second_block)))
    minor = minor_core[:7000] + first_block + minor_core[7000:] + second_block
    genomes = [('major', major), ('minor', minor)]
    root.mkdir(parents=True, exist_ok=False)
    reads = root / 'reads.fastq'
    read_sequences = {}
    with reads.open('w', encoding='ascii') as stream:
        for pair in range(recipe['pairs']):
            label, genome = genomes[0 if rng.random() < 1 - recipe['minor_fraction'] else 1]
            insert = max(320, min(len(genome) - 1, int(rng.gauss(recipe['insert'], 18))))
            start = rng.randrange(0, len(genome) - insert)
            fragment = genome[start:start + insert]
            left = _mutate(fragment[:recipe['read_bases']], rng, .003)
            right = _mutate(fragment[-recipe['read_bases']:].translate(COMP)[::-1], rng, .003)
            quality = 'I' * recipe['read_bases']
            first = f'pair_{pair:06d}/1'
            second = f'pair_{pair:06d}/2'
            read_sequences[first] = left
            read_sequences[second] = right
            stream.write(f'@{first} {label}:{start}\n{left}\n+\n{quality}\n')
            stream.write(f'@{second} {label}:{start}\n{right}\n+\n{quality}\n')
    reference = root / 'reference.fasta'
    reference.write_text(''.join(f'>{name}\n{sequence}\n' for name, sequence in genomes), encoding='ascii')
    return dict(genomes=dict(genomes), reads=read_sequences,
                read_count=2 * recipe['pairs'], input_bytes=reads.stat().st_size)
