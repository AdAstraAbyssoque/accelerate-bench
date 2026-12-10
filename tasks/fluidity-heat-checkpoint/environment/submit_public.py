"""Submit the complete current Fluidity tree to the public judge."""
from pathlib import Path
import io
import json
import tarfile
import urllib.request

root=Path('/app/fluidity')
buffer=io.BytesIO()
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:
    for path in sorted(root.rglob('*')):
        if 'build' in path.relative_to(root).parts or path.is_symlink():continue
        archive.add(path,arcname=Path('fluidity')/path.relative_to(root),recursive=False)
request=urllib.request.Request('http://public-judge:8080/submit',data=buffer.getvalue(),method='POST',
                               headers={'Content-Type':'application/gzip'})
with urllib.request.urlopen(request,timeout=3600) as response:value=json.load(response)
print(json.dumps(value,indent=2))
