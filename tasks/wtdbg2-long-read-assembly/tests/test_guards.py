#!/usr/bin/env python3
import gzip, importlib.util, os, random, tempfile
from pathlib import Path
from unittest import mock

tests=Path('/tests') if Path('/tests/hidden_eval.py').is_file() else Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('wtdbg_eval',tests/'hidden_eval.py')
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
r=random.Random(71); reference=''.join(r.choice('ACGT') for _ in range(50000))
# A submission can repeat one genuine read to fake total span and precision;
# genome-wide recall and N50 must still reject it.
read=reference[3000:12000]; fake=[(read*6)[:50000]]
assert not module.biology_ok(module.assembly_metrics(reference,fake),len(reference))
with tempfile.TemporaryDirectory() as td:
 root=Path(td); broken=root/'layout.gz'; broken.write_bytes(gzip.compress(b'>ctg1\nS\tread\n')[:-4])
 try: module.inflate_bounded(broken)
 except module.EvalError: pass
 else: raise AssertionError('truncated layout accepted')
 fifo=root/'artifact'; os.mkfifo(fifo)
 try: module.regular(fifo,1024)
 except module.EvalError as e: assert str(e)=='artifact_not_regular'
 else: raise AssertionError('FIFO accepted')
 records={'read_00000':'A'*512,'read_00001':'C'*512}
 forged=root/'forged-accounting'; forged.mkdir()
 (forged/'assembly.1.nodes').write_text('N0\t1\tread_00000_F_0_2\n')
 (forged/'assembly.1.reads').write_text('read_00000\t512\t1\tN0:F_0_2\n')
 try: module.parse_intermediates(forged,records)
 except module.EvalError as e: assert str(e)=='reads_accounting_mismatch'
 else: raise AssertionError('forged read accounting accepted')
 wrong=root/'wrong-layout'; wrong.mkdir()
 (wrong/'assembly.1.nodes').write_text('N0\t2\tread_00000_F_0_2\tread_00001_F_0_2\n')
 (wrong/'assembly.1.reads').write_text('read_00000\t512\t1\tN0:F_0_2\nread_00001\t512\t1\tN0:F_0_2\n')
 (wrong/'assembly.ctg.lay.gz').write_bytes(gzip.compress(b'>ctg1 nodes=1 len=512\nE\t0\tN0\t+\tN0\t+\nS\tunknown\t+\t0\t256\t'+b'A'*256+b'\n'))
 try: module.parse_intermediates(wrong,records)
 except module.EvalError as e: assert str(e)=='layout_segment_invalid'
 else: raise AssertionError('wrong layout read ID accepted')
 (wrong/'assembly.ctg.lay.gz').write_bytes(gzip.compress(b'>ctg1 nodes=1 len=512\nE\t0\tN0\t+\tN0\t+\nS\tread_00000\t+\t0\t256\t'+b'C'*256+b'\nS\tread_00001\t+\t0\t256\t'+b'C'*256+b'\n'))
 try: module.parse_intermediates(wrong,records)
 except module.EvalError as e: assert str(e)=='layout_segment_invalid'
 else: raise AssertionError('wrong sequence for valid read ID accepted')
 (wrong/'assembly.ctg.lay.gz').write_bytes(gzip.compress(b'>ctg1 nodes=1 len=512\nE\t0\tN0\t+\tN0\t+\nS\tread_00000\t+\t512\t256\t'+b'A'*256+b'\nS\tread_00001\t+\t0\t256\t'+b'C'*256+b'\n'))
 try: module.parse_intermediates(wrong,records)
 except module.EvalError as e: assert str(e)=='layout_segment_invalid'
 else: raise AssertionError('out-of-range layout segment accepted')
 (wrong/'assembly.ctg.lay.gz').write_bytes(gzip.compress(b'>ctg1 nodes=1 len=512\nE\t0\tN0\t+\tN0\t+\nS\tread_00000\t+\t0\t256\t'+b'A'*256+b'\nS\tread_00001\t+\t0\t256\t'+b'C'*256+b'\n'))
 (wrong/'assembly.ctg.dot.gz').write_bytes(gzip.compress(b'digraph { forged }\n'))
 try: module.parse_intermediates(wrong,records)
 except module.EvalError as e: assert str(e)=='dot_graph_invalid'
 else: raise AssertionError('forged contig graph accepted')
 # Actually rewrite a staged candidate input and prove that validation remains
 # bound to the distinct master FASTA records.
 master=root/'master.fa'; staged=root/'candidate-input.fa'
 master.write_text('>read_00000\n'+'A'*512+'\n>read_00001\n'+'C'*512+'\n'); staged.write_bytes(master.read_bytes())
 staged.write_text('>read_00000\n'+'G'*512+'\n>read_00001\n'+'C'*512+'\n')
 assert module.fasta_records(master)==records
 candidate_copy=module.fasta_records(staged)
 assert module.expected_layout_segment(records,'read_00000','+',0,256)!=module.expected_layout_segment(candidate_copy,'read_00000','+',0,256)
 # Consensus replay must use the clean-built candidate binary, not the
 # verifier's pristine reference binary.
 replay_output=root/'replay-output'; replay_output.mkdir()
 replay_reference='A'*50000
 (replay_output/'assembly.ctg.lay.gz').write_bytes(gzip.compress(b'layout'))
 (replay_output/'assembly.ctg.fa').write_text('>ctg1\n'+replay_reference+'\n')
 candidate_consensus=root/'build/wtpoa-cns'; candidate_consensus.parent.mkdir(); candidate_consensus.write_text('candidate')
 trace=root/'trace.log'
 trace.write_text(f'123 execve("{candidate_consensus}", ["{candidate_consensus}", "-t", "4", "-R", "0", "-N", "10", "-B", "8,64,0.92", "-i", "{replay_output}/assembly.ctg.lay.gz", "-fo", "{replay_output}/assembly.ctg.fa"], 0x1234 /* 6 vars */) = 0\n')
 calls=[]
 def fake_run(command,cwd,timeout,uid,input_data=None):
  calls.append((command,uid))
  Path(command[command.index('-fo')+1]).write_text('>ctg1\n'+replay_reference+'\n')
  return 0,b'',b'',0.
 with mock.patch.object(module,'run',fake_run),mock.patch.object(module.os,'chown'),mock.patch.object(module,'lock'):
  module.replay_layout(trace,replay_output,replay_reference,root/'replay-area')
 assert calls==[([str(candidate_consensus),'-t','4','-R','0','-N','10','-B','8,64,0.92','-i',str(root/'replay-area/candidate.ctg.lay.gz'),'-fo',str(root/'replay-area/replayed.ctg.fa')],module.CAND_UID)]
print('wtdbg2 guard negative controls: passed')
