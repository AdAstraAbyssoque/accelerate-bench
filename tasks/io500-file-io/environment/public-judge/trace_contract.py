"""Kernel-observed POSIX IO coverage, independent of submitted log messages.

The supported data path is open/read/write/pread/pwrite/lseek/fsync. mmap and
other bulk IO on benchmark data are rejected explicitly, not silently counted.
No file digests are used. All retained IOR bytes are compared directly.
"""
import ast
from collections import defaultdict
import os
from pathlib import Path
import re
import stat
import struct

from io_checks import read_regular


def arguments(text):
    result=[]; start=0; depth=0; quoted=False; escaped=False
    for index,char in enumerate(text):
        if quoted:
            if escaped: escaped=False
            elif char=='\\': escaped=True
            elif char=='"': quoted=False
        elif char=='"': quoted=True
        elif char in '([{': depth+=1
        elif char in ')]}': depth-=1
        elif char==',' and depth==0:
            result.append(text[start:index].strip()); start=index+1
    result.append(text[start:].strip())
    return result


def quoted(text):
    if not text.startswith('"') or not text.endswith('"'):
        raise ValueError('trace_string_incomplete')
    return ast.literal_eval(text)


def events(trace):
    pending={}; rows=[]
    for order,line in enumerate(trace.splitlines()):
        match=re.match(r'^(\d+)\s+(\d+\.\d+)\s+(.*)$',line)
        if not match: raise ValueError('trace_line_invalid')
        pid=int(match[1]); text=match[3]; resumed_call=None
        if text.startswith(('---','+++')): continue
        if text.endswith('<unfinished ...>'):
            if pid in pending: raise ValueError('trace_nested_unfinished')
            pending[pid]=(order,text[:-16]);continue
        if text.startswith('<... '):
            resumed=re.match(r'<\.\.\. (\w+) resumed>(.*)',text)
            if not resumed or pid not in pending: raise ValueError('trace_resume_invalid')
            order,prefix=pending.pop(pid);text=prefix+resumed[2];resumed_call=resumed[1]
        match=re.match(r'^(\w+)\((.*)\)\s+=\s+(-?\d+|0x[0-9a-f]+)(?:\s|$)',text)
        if not match:
            # wait4 restart pseudo-returns report no completed syscall. They do
            # not change the process/fd/IO state consumed by observe().
            if re.fullmatch(r'wait4\(.*\)\s+=\s+\? ERESTARTSYS \(To be restarted if SA_RESTART is set\)',text):
                if resumed_call not in (None,'wait4'):
                    raise ValueError('trace_resume_invalid')
                continue
            if re.match(r'(exit|exit_group)\(',text):continue
            raise ValueError('trace_syscall_invalid:'+text[:100])
        rows.append((order,pid,match[1],arguments(match[2]),int(match[3],0)))
    if pending: raise ValueError('trace_unfinished_at_exit')
    return sorted(rows)


def merged_length(ranges, size):
    cursor=0
    for start,end in sorted(ranges):
        if start<0 or end>size or end<start: raise ValueError('data_range_invalid')
        if start>cursor: raise ValueError('data_coverage_hole')
        cursor=max(cursor,end)
    if cursor!=size: raise ValueError('data_coverage_incomplete')
    return cursor


def observe(trace, cwd):
    states={}; files=defaultdict(lambda:dict(create=0,stat=0,delete=0,read=[],write=[],sync=0,enumerate=0))
    def state(pid):
        if pid not in states:
            if states: raise ValueError('trace_unknown_process')
            states[pid]={'cwd':[cwd], 'fd':{}, 'exec_count':0}
        return states[pid]
    def resolve(s,name,at='AT_FDCWD'):
        # Linux temporarily hides setpriv's memory after its UID transition.
        # This exception ends with its exec of mpirun, before submitted code.
        if not name.startswith('"') and s['exec_count']<2:
            return None
        name=quoted(name)
        base=s['cwd'][0] if at=='AT_FDCWD' else s['fd'].get(int(at),{}).get('path')
        if name.startswith('/'):return os.path.normpath(name)
        if base is None:return None
        return os.path.normpath(os.path.join(base,name))
    def relevant(path):return path and path.startswith(cwd+'/data/')
    for order,pid,call,args,ret in events(trace):
        s=state(pid)
        if ret<0:continue
        if call in ('clone','clone3','fork','vfork'):
            states[ret]={'exec_count':s['exec_count'], 'cwd':s['cwd'] if 'CLONE_FS' in ','.join(args) else list(s['cwd']),
                         'fd':s['fd'] if 'CLONE_FILES' in ','.join(args) else dict(s['fd'])}
        elif call in ('execve','execveat'):
            s['exec_count']+=1
            s['fd']={fd:entry for fd,entry in s['fd'].items() if not entry.get('cloexec')}
        elif call=='chdir':s['cwd'][0]=resolve(s,args[0])
        elif call=='fchdir':s['cwd'][0]=s['fd'][int(args[0])]['path']
        elif call in ('open','openat','creat'):
            path=resolve(s,args[1],args[0]) if call=='openat' else resolve(s,args[0])
            flags=args[2] if call=='openat' else args[1]
            s['fd'][ret]={'path':path,'offset':0,'cloexec':'O_CLOEXEC' in flags}
            if relevant(path) and ('O_CREAT' in flags or call=='creat'):
                files[path]['create']+=1
        elif call=='close':s['fd'].pop(int(args[0]),None)
        elif call in ('dup','dup2','dup3'):
            entry=s['fd'].get(int(args[0]))
            if entry is not None:s['fd'][ret]=entry
        elif call=='lseek':
            if int(args[0]) in s['fd']:s['fd'][int(args[0])]['offset']=ret
        elif call in ('read','write','pread64','pwrite64'):
            entry=s['fd'].get(int(args[0]))
            if entry is None:continue
            path=entry['path']; offset=int(args[3]) if call.startswith('p') else entry['offset']
            if not call.startswith('p'):entry['offset']+=ret
            if relevant(path) and ret:
                kind='read' if 'read' in call else 'write'
                files[path][kind].append((offset,offset+ret))
                if '/mdtest-hard/' in path:
                    # strace captures complete 3901-byte mdtest buffers.
                    data=quoted(args[1]).encode('latin1')
                    item=int(path.rsplit('.',1)[1])
                    expected=struct.pack('<Q',item)+bytes((i+1)%256 for i in range(8,3901))
                    if len(data)<ret or data[:ret]!=expected[offset:offset+ret]:
                        raise ValueError('mdtest_content_mismatch')
        elif call in ('newfstatat','stat','lstat','statx'):
            path=resolve(s,args[1],args[0]) if call in ('newfstatat','statx') else resolve(s,args[0])
            if relevant(path):files[path]['stat']+=1
        elif call in ('unlink','unlinkat'):
            path=resolve(s,args[1],args[0]) if call=='unlinkat' else resolve(s,args[0])
            if relevant(path):files[path]['delete']+=1
        elif call in ('fsync','fdatasync','getdents64'):
            path=s['fd'].get(int(args[0]),{}).get('path')
            if relevant(path):files[path]['enumerate' if call=='getdents64' else 'sync']+=int(ret>0 if call=='getdents64' else ret==0)
        elif call=='mmap':
            path=s['fd'].get(int(args[4]),{}).get('path')
            if relevant(path):raise ValueError('unsupported_benchmark_mmap')
        elif call in ('readv','writev','preadv','pwritev','sendfile','splice','copy_file_range'):
            fds=[int(args[0])]
            if call in ('sendfile','copy_file_range','splice'):fds.append(int(args[1] if call=='sendfile' else args[2]))
            if any(relevant(s['fd'].get(fd,{}).get('path')) for fd in fds):
                raise ValueError('unsupported_benchmark_bulk_io')
        elif call=='io_uring_setup':raise ValueError('unsupported_benchmark_io_uring')
        elif call in ('rename','renameat','renameat2','link','linkat','symlink','symlinkat'):
            if any('/data/' in arg or 'ior-' in arg or 'mdtest-' in arg for arg in args):
                raise ValueError('unsupported_benchmark_link_or_rename')
    return {path[len(cwd)+1:]: value for path,value in files.items()}


def validate(case, recipe, trace, original_cwd=None):
    entries=total=0
    for tree in (case/'data',case/'results'):
        if not stat.S_ISDIR(tree.lstat().st_mode):raise ValueError('output_directory_required')
        for current,dirs,names in os.walk(tree,followlinks=False):
            for name in dirs+names:
                entry=Path(current)/name;info=entry.lstat();entries+=1;total+=info.st_size
                if entries>20000 or total>256*1024**2:raise ValueError('output_tree_limit_exceeded')
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise ValueError('output_special_file_rejected')
    ranks=recipe['ranks']; n=recipe['metadata_items']; signature=recipe['signature']
    observed=observe(trace,str(original_cwd or case))
    expected_files={}
    transfer=recipe['transfer']; block=recipe['block']; segments=recipe['segments']
    for rank in range(ranks):
        payload=b''.join(struct.pack('<QQ',(rank<<32)|signature,offset+8) for offset in range(0,transfer,16))
        name=f'data/ior-easy/ior_file_easy.{rank:08d}'
        data=read_regular(case/name,block)
        if len(data)!=block or any(data[start:start+transfer]!=payload for start in range(0,block,transfer)):
            raise ValueError('ior_easy_full_content_mismatch')
        expected_files[name]=block
    payload=b''.join(b''.join(struct.pack('<QQ',(rank<<32)|signature,offset+8) for offset in range(0,47008,16)) for rank in range(ranks))
    hard=payload*segments
    if read_regular(case/'data/ior-hard/file',len(hard))!=hard:raise ValueError('ior_hard_full_content_mismatch')
    expected_files['data/ior-hard/file']=len(hard)
    for name,size in expected_files.items():
        row=observed.get(name,{})
        if row.get('create',0)<1 or row.get('sync',0)<1:raise ValueError('ior_create_or_sync_missing')
        for kind in ('read','write'):merged_length(row[kind],size)
    metadata={}
    for kind in ('easy','hard'):
        rows={name:row for name,row in observed.items() if f'/mdtest-{kind}/' in name and '/file.mdtest.' in name}
        identities={tuple(map(int,name.split('/file.mdtest.')[1].split('.'))) for name in rows}
        if len(rows)!=ranks*n or identities!={(rank,item) for rank in range(ranks) for item in range(n)}:
            raise ValueError('mdtest_file_identity_or_count_mismatch')
        for name,row in rows.items():
            if row['create']!=1 or row['delete']!=1 or row['stat']<1:
                raise ValueError('mdtest_lifecycle_incomplete')
            if kind=='hard':
                merged_length(row['write'],3901);merged_length(row['read'],3901)
        directories={name.rsplit('/',1)[0] for name in rows}
        if any(observed.get(name,{}).get('enumerate',0)<1 for name in directories):
            raise ValueError('parallel_find_directory_not_enumerated')
        metadata[kind]=len(rows)
    # No metadata benchmark files may survive their mandatory delete phases.
    actual={str(path.relative_to(case)) for path in (case/'data').rglob('*') if path.is_file()}
    if actual!=set(expected_files):raise ValueError('final_filesystem_state_mismatch')
    result=read_regular(case/'results/result.txt',2*1024**2).decode()
    found=re.search(r'(?m)^found\s*=\s*(\d+)',result)
    total=re.search(r'(?m)^total-files\s*=\s*(\d+)',result)
    expected_found=ranks*sum('01' in str(item) for item in range(n))
    if expected_found==0 or not found or int(found[1])!=expected_found or not total or int(total[1])!=2*ranks*n+ranks+1:
        raise ValueError('parallel_find_result_mismatch')
    return {'ior_bytes_checked':sum(expected_files.values()),'metadata_files':metadata,
            'find_matches':expected_found,'find_total_files':int(total[1]),
            'all_data_ranges_read_and_written':True,'mdtest_content_checked':True}
