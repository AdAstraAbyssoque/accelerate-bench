#!/usr/bin/env python3
import os,tarfile
from pathlib import Path
r=Path(__file__).resolve().parent; out=r/'submission.tar.gz'
if out.exists(): out.unlink()
with tarfile.open(out,'w:gz',format=tarfile.PAX_FORMAT) as t:
 for n in ('wtdbg2','build_and_run.sh','prepare_dataset.py','validate_assembly.py','output_validation.py','workloads'): t.add(r/n,arcname=n)
os.chmod(out,0o600); print(out)
