#!/bin/bash
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."
tar --format=ustar --sort=name --mtime='2020-01-01 UTC' --owner=0 --group=0 --numeric-owner --mode=0644 -cf /tmp/google-release.tar app.py accounts.py ai_multi.py jobs.py providers.py requirements.txt google_oidc.py 005_google_oidc.sql
sha256sum /tmp/google-release.tar
python3 - <<'PY'
import pathlib,tarfile,io,hashlib
names='app.py accounts.py ai_multi.py jobs.py providers.py requirements.txt google_oidc.py 005_google_oidc.sql'.split()
with tarfile.open('/tmp/google-independent.tar','w',format=tarfile.USTAR_FORMAT) as t:
    for name in names:
        data=pathlib.Path(name).read_bytes()
        i=tarfile.TarInfo(name);i.size=len(data);i.mode=0o644;i.mtime=1577836800
        t.addfile(i,io.BytesIO(data))
a=pathlib.Path('/tmp/google-release.tar').read_bytes()
b=pathlib.Path('/tmp/google-independent.tar').read_bytes()
assert a==b
print('Independent SHA-256:',hashlib.sha256(b).hexdigest())
PY
