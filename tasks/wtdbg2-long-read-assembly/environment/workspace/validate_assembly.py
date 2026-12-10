#!/usr/bin/env python3
"""Public biological and structural checks shared with final evaluation."""
import argparse
import json
from pathlib import Path
from output_validation import assembly_metrics, biology_ok, fasta, fasta_records, validate_output

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('reference', type=Path)
    p.add_argument('assembly', type=Path)
    p.add_argument('--reads', type=Path)
    p.add_argument('--output-dir', type=Path)
    a = p.parse_args()
    if bool(a.reads) != bool(a.output_dir):
        p.error('--reads and --output-dir must be supplied together')
    reference = ''.join(fasta(a.reference))
    m = (validate_output(a.output_dir, reference, fasta_records(a.reads))
         if a.reads else assembly_metrics(reference, fasta(a.assembly)))
    report = {k: v for k, v in m.items() if k not in ('kmers', 'sequences')}
    report['correct'] = biology_ok(m, len(reference))
    report['structural_checks'] = bool(a.reads)
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if report['correct'] else 1)
