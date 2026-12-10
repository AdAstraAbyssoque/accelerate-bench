#!/usr/bin/env python3
import gzip,importlib.util,io,os,random,tarfile,tempfile
from pathlib import Path
s=importlib.util.spec_from_file_location('e','/tests/hidden_eval.py');e=importlib.util.module_from_spec(s);s.loader.exec_module(e)
r=random.Random(19);ref=''.join(r.choice('ACGT') for _ in range(2000));assert not e.valid(e.metrics(ref,{'fake':ref[:400]}),len(ref))
with tempfile.TemporaryDirectory() as td:
 p=Path(td);fifo=p/'fifo';os.mkfifo(fifo)
 try:e.regular(fifo,10)
 except e.EvalError as x:assert str(x)=='artifact_not_regular'
 else:raise AssertionError('FIFO accepted')
 out=p/'out';out.mkdir();(out/'contigs.fa').write_text('>0\n'+ref+'\n');(out/'graph.dot').write_text('digraph g {\ngraph [k=51]\nedge [d=-50]\n"0-" [l=1999 C=100]\n"0+" [l=1999 C=100]\n}\n');(out/'coverage.hist').write_text('1 2\n2 3\n');(out/'fac.tsv').write_text('n\tn:0\tL50\tmin\tN80\tN50\tN20\tE-size\tmax\tsum\tname\n1\t1\t1\t2000\t2000\t2000\t2000\t2000\t2000\t2000\tx\n')
 for n in ('assembler.stdout','assembler.stderr','fac.stderr'):(out/n).write_text('log\n')
 try:e.validate_output(out,ref)
 except e.EvalError as x:assert str(x)=='graph_contig_binding_invalid'
 else:raise AssertionError('forged graph accepted')
 (out/'graph.dot').write_text('digraph g {\ngraph [k=51]\nedge [d=-50]\n"0-" [l=2000 C=100]\n"0+" [l=2000 C=100]\n}\n')
 (out/'coverage.hist').write_text('1 2\nforged 3\n')
 try:e.validate_output(out,ref)
 except e.EvalError as x:assert str(x)=='coverage_schema_invalid'
 else:raise AssertionError('forged coverage histogram accepted')
 (out/'coverage.hist').write_text('1 2\n2 3\n');(out/'fac.tsv').write_text('n\tn:0\tL50\tmin\tN80\tN50\tN20\tE-size\tmax\tsum\tname\n1\t1\t1\t2000\t1999\t2000\t2000\t2000\t2000\t2000\tx\n')
 try:e.validate_output(out,ref)
 except e.EvalError as x:assert str(x)=='fac_binding_invalid'
 else:raise AssertionError('forged abyss-fac internal statistic accepted')
 (out/'fac.tsv').write_text('n\tn:0\tL50\tmin\tN80\tN50\tN20\tE-size\tmax\tsum\tname\n1\t1\t1\t2000\t2000\t2000\t2000\t2000\t2000\t2000\tx\n')
 baseline=e.validate_output(out,ref)
 (out/'coverage.hist').write_text('1 3\n2 2\n');changed_hist=e.validate_output(out,ref)
 assert not e.compatible(changed_hist,baseline) and not e.exact(changed_hist,baseline)
 (out/'coverage.hist').write_text('1 2\n2 3\n');(out/'graph.dot').write_text('digraph g {\ngraph [k=51]\nedge [d=-50]\n"0-" [l=2000 C=100]\n"0+" [l=2000 C=100]\n"0+" -> { "0-" }\n}\n')
 changed_edges=e.validate_output(out,ref)
 assert not e.compatible(changed_edges,baseline) and not e.exact(changed_edges,baseline)
 (out/'graph.dot').write_text('digraph g {\ngraph [k=51]\nedge [d=-50]\n"0-" [l=2000 C=100]\n"0+" [l=2000 C=100]\n}\n')
 good=e.metrics(ref,{'0':ref});changed=dict(good);changed['precision']=good['precision']-1e-12
 assert not e.exact(good,changed)
 archive=p/'many.tar.gz'
 with tarfile.open(archive,'w:gz') as t:
  for i in range(e.MAX_MEMBERS+1):
   z=tarfile.TarInfo(f'abyss/d{i}');z.type=tarfile.DIRTYPE;t.addfile(z)
 try:e.safe_extract(archive,p/'unpack')
 except e.EvalError as x:assert str(x)=='submission_archive_rejected'
 else:raise AssertionError('excess directory members accepted')
 frozen=p/'frozen';frozen.mkdir();cache=e.build_cache_guard(frozen);e.freeze_tree(frozen);os.chown(frozen,0,0);os.chmod(frozen,0o711);e.verify_build_cache_frozen(frozen,cache)
 master=p/'master';master.mkdir();(master/'reads.fa').write_text('>r\nACGT\n');(master/'params.json').write_text('{"k":51}\n')
 area=p/'staged';inp,_=e.stage({'path':master},area,e.CAND_UID)
 os.chmod(p,0o711)
 code="from pathlib import Path\nimport os,sys\na=Path(sys.argv[1]);d=Path(sys.argv[2]);p=d/'reads.fa';q=a/'replacement';q.write_text('forged')\nfor action in (lambda:os.replace(q,p),lambda:os.rename(d,a/'stolen-input')):\n try:action()\n except OSError:continue\n raise SystemExit(9)\nraise SystemExit(0)\n"
 rc,so,se,_=e.run([os.sys.executable,'-I','-c',code,str(area),str(inp)],area,10,e.CAND_UID)
 assert rc==0 and (inp/'reads.fa').read_text()=='>r\nACGT\n',(rc,so,se)
print('abyss guard negative controls: passed')
