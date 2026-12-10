"""Bounded regular-file access after all submitted processes have exited."""
import os
import stat

def read_regular(path,maximum):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=maximum:
            raise ValueError('invalid_output_file')
        data=stream.read(maximum+1)
    if len(data)!=info.st_size:raise ValueError('output_changed_during_read')
    return data
