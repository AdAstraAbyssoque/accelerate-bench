import random,re
from typing import Any
class HiddenEvalError(ValueError):pass
SEED_RE = re.compile(r'^[0-9a-f]{32}$')

FAMILY_CONTRACT = {
    'nucleotide_phylogeny': ('DNA', 'nst=1,rates=equal', 'ACGT'),
    'amino_acid_or_mixed_model': ('PROTEIN', 'aamodelpr=mixed', 'ACDEFGHIKLMNPQRSTVWY'),
}

def _render_alignment(case: dict[str, Any]) -> bytes:
    contract = FAMILY_CONTRACT.get(case.get('family'))
    seed = case.get('generator_seed')
    if contract is None or not isinstance(seed, str) or SEED_RE.fullmatch(seed) is None:
        raise HiddenEvalError('private_material_invalid')
    datatype, _model, alphabet = contract
    rng = random.Random(int(seed, 16))
    marker = int(seed[:8], 16)
    rows: list[str] = []
    for taxon_index in range(case['ntax']):
        values = [rng.choice(alphabet) for _ in range(case['nchar'])]
        for offset in range(5):
            position = (marker * 29 + taxon_index * 17 + offset * 31) % case['nchar']
            values[position] = alphabet[(marker + taxon_index + offset) % len(alphabet)]
        name = f'{datatype.casefold()}_generated_{taxon_index + 1:03d}'
        rows.append(f'    {name:<25} {"".join(values)}')
    text = (
        '#NEXUS\n'
        '[AccelBench generated scale alignment; no competition payload.]\n'
        'begin data;\n'
        f'    dimensions ntax={case["ntax"]} nchar={case["nchar"]};\n'
        f'    format datatype={datatype} missing=? gap=-;\n'
        '    matrix\n' + '\n'.join(rows) + '\n    ;\nend;\n'
    )
    return text.encode('ascii')
