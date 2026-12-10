"""Ownership transitions for trees while no participant process is live."""
import os,stat
from pathlib import Path

def permissions(root,uid,writable):
 for current,directories,files in os.walk(root,followlinks=False):
  for path in [Path(current),*(Path(current)/name for name in directories+files)]:
   info=path.lstat()
   if stat.S_ISLNK(info.st_mode):raise ValueError('native_tree_link_rejected')
   if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):raise ValueError('native_tree_member_rejected')
   fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
   try:
    os.fchown(fd,uid,uid);mode=0o755 if stat.S_ISDIR(info.st_mode) or info.st_mode&0o111 else 0o644
    os.fchmod(fd,mode if writable else mode&~0o222)
   finally:os.close(fd)
