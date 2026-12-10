"""Python 3.6 compatible container, process and IPC boundaries."""
import errno,json,os,shutil,subprocess,sys
from pathlib import Path

CAPABILITY_NAMES=(
 'chown','dac_override','dac_read_search','fowner','fsetid','kill','setgid','setuid','setpcap',
 'linux_immutable','net_bind_service','net_broadcast','net_admin','net_raw','ipc_lock','ipc_owner',
 'sys_module','sys_rawio','sys_chroot','sys_ptrace','sys_pacct','sys_admin','sys_boot','sys_nice',
 'sys_resource','sys_time','sys_tty_config','mknod','lease','audit_write','audit_control','setfcap',
 'mac_override','mac_admin','syslog','wake_alarm','block_suspend','audit_read')

def _drop_argument():
 line=next(x for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('CapBnd:'))
 mask=int(line.split()[1],16)
 if mask>>len(CAPABILITY_NAMES):raise ValueError('unsupported evaluator capability boundary')
 return ','.join('-'+name for bit,name in enumerate(CAPABILITY_NAMES) if mask&(1<<bit))

def uid_pids(uid):
 result=set();own=Path('/proc/self/cgroup').read_text()
 for directory in Path('/proc').glob('[0-9]*'):
  try:
   if (directory/'cgroup').read_text()!=own:continue
   fields=next(x for x in (directory/'status').read_text().splitlines() if x.startswith('Uid:')).split()[1:]
   if str(uid) in fields:result.add(int(directory.name))
  except (OSError,StopIteration):pass
 return result

def protect_shared_scratch():
 if not (Path('/.dockerenv').exists() or Path('/run/.containerenv').exists()):raise ValueError('judge_container_required')
 for name in ('/app','/logs','/workspace','/home'):
  try:fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  except FileNotFoundError:continue
  try:
   try:os.fchown(fd,0,0);os.fchmod(fd,0o700)
   except OSError as error:
    if error.errno!=errno.EROFS or not os.fstatvfs(fd).f_flag&os.ST_RDONLY:raise
  finally:os.close(fd)
 for name in ('/tmp','/var/tmp','/run/lock'):
  path=Path(name)
  if path.exists():
   mode=path.stat().st_mode&0o7777
   if mode&0o022:
    try:path.chmod(mode&~0o022)
    except OSError as error:
     if error.errno!=errno.EROFS or not os.statvfs(path).f_flag&os.ST_RDONLY:raise

def cleanup_shared_ipc(uid):
 for name in ('/dev/shm','/dev/mqueue'):
  root=Path(name)
  if not root.exists():continue
  for path in root.iterdir():
   if path.lstat().st_uid==uid:
    if path.is_dir() and not path.is_symlink():shutil.rmtree(str(path))
    else:path.unlink()
 objects={}
 for kind,identifier in (('shm','shmid'),('sem','semid'),('msg','msqid')):
  path=Path('/proc/sysvipc')/kind
  if not path.exists():continue
  lines=path.read_text().splitlines()
  if not lines:continue
  header=lines[0].split();rows=[dict(zip(header,line.split())) for line in lines[1:]]
  ids=[int(row[identifier]) for row in rows if int(row['cuid'])==uid]
  if ids:objects[kind]=ids
 if objects:
  code='''import ctypes,json,sys\nlibc=ctypes.CDLL(None,use_errno=True)\nfor kind,ids in json.loads(sys.argv[1]).items():\n for ident in ids:\n  result=libc.semctl(ident,0,0) if kind=="sem" else getattr(libc,kind+"ctl")(ident,0,None)\n  if result!=0 and ctypes.get_errno() not in (22,43):raise SystemExit(1)\n'''
  command=['/usr/bin/setpriv','--reuid',str(uid),'--regid',str(uid),'--clear-groups','--no-new-privs']
  drop=_drop_argument()
  if drop:command.append('--bounding-set='+drop)
  command += [sys.executable,'-I','-c',code,json.dumps(objects)]
  result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=5,env={'PATH':'/usr/local/bin:/usr/bin:/bin'})
  if result.returncode:raise ValueError('shared_ipc_cleanup_failed')
