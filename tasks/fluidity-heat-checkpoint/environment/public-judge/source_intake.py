"""Strict complete Fluidity source intake without identity hashes."""
import os
from pathlib import Path
import stat
import tarfile

MAX_MEMBERS=8000
MAX_TOTAL=384*1024**2
MAX_FILE=40*1024**2
REJECT_SUFFIXES={'.o','.mod','.a','.so','.pyc','.class'}
REQUIRED=(
 'configure','Makefile.in','main/mainfl.F90','main/Fluids.F90',
 'tools/Flredecomp.F90','tools/Flredecomp_main.cpp',
 'tests/heat_2d_dg/heat.flml','tests/heat_2d_dg/src/square.msh',
 'tests/lagrangian_detectors_checkpoint/lagrangian_detectors.flml',
 'tests/lagrangian_detectors_checkpoint/square.geo','SOURCE_RELEASE',
)


def _artifact(name,data):
    return (Path(name).suffix.lower() in REJECT_SUFFIXES or data.startswith(b'\x7fELF')
            or data.startswith(b'MZ') or data.startswith(b'!<arch>\n'))


def snapshot(source:Path,destination:Path):
    if not stat.S_ISDIR(source.lstat().st_mode):raise ValueError('source_directory_required')
    destination.mkdir(mode=0o755)
    members=total=0
    for current,directories,files in os.walk(source,followlinks=False):
        relative=Path(current).relative_to(source)
        directories.sort();files.sort()
        for name in directories:
            path=Path(current)/name;members+=1
            if members>MAX_MEMBERS or not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError('source_nonregular_member_rejected')
            (destination/relative/name).mkdir(mode=0o755)
        for name in files:
            path=Path(current)/name
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as stream:
                info=os.fstat(stream.fileno());members+=1;total+=info.st_size
                if (not stat.S_ISREG(info.st_mode) or info.st_size>MAX_FILE or total>MAX_TOTAL
                    or members>MAX_MEMBERS):raise ValueError('source_limits_exceeded')
                data=stream.read(MAX_FILE+1)
                if len(data)!=info.st_size:raise ValueError('source_changed_during_intake')
            suffix=Path(name).suffix.lower()
            if _artifact(name,data):
                raise ValueError('submitted_build_artifact_rejected')
            target=destination/relative/name;target.write_bytes(data)
            target.chmod(0o555 if info.st_mode&0o111 else 0o444)
    if members==0 or any(not (destination/name).is_file() for name in REQUIRED):
        raise ValueError('complete_source_tree_required')
    if (destination/'SOURCE_RELEASE').read_text(errors='strict').strip()!='fluidity/4.1.16':
        raise ValueError('source_release_contract_rejected')
    return {'members':members,'bytes':total,'identity_hash_used':False}


def extract(archive:Path,destination:Path):
    if archive.is_symlink() or not stat.S_ISREG(archive.lstat().st_mode):raise ValueError('archive_regular_file_required')
    destination.mkdir(mode=0o755);seen=set();total=0
    with tarfile.open(archive,'r:gz') as handle:
        for member in handle:
            relative=Path(member.name)
            if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0]!='fluidity':raise ValueError('archive_path_rejected')
            if member.name in seen or len(seen)>=MAX_MEMBERS:raise ValueError('archive_members_rejected')
            seen.add(member.name);target=destination/relative
            if member.isdir():target.mkdir(parents=True,exist_ok=True);continue
            total+=member.size
            if not member.isfile() or member.size>MAX_FILE or total>MAX_TOTAL:raise ValueError('archive_member_rejected')
            target.parent.mkdir(parents=True,exist_ok=True)
            stream=handle.extractfile(member)
            if stream is None:raise ValueError('archive_member_rejected')
            data=stream.read(MAX_FILE+1)
            if len(data)!=member.size or _artifact(member.name,data):raise ValueError('archive_content_rejected')
            with target.open('xb') as output:output.write(data)
            target.chmod(0o555 if member.mode&0o111 else 0o444)
    root=destination/'fluidity'
    if any(not (root/name).is_file() for name in REQUIRED):raise ValueError('complete_source_tree_required')
    return root
