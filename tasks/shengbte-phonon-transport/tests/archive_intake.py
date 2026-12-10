import tarfile
from pathlib import Path
def extract_archive(archive,destination):
 destination.mkdir()
 with tarfile.open(archive,'r:gz') as t:
  members=t.getmembers()
  if len(members)!=1 or members[0].name!='Src/conductivity.f90' or not members[0].isfile() or members[0].size>1024*1024:raise ValueError('archive_member_rejected')
  (destination/'Src').mkdir();(destination/'Src/conductivity.f90').write_bytes(t.extractfile(members[0]).read())
