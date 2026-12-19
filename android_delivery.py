"""Opt-in owner-only APK delivery. No arbitrary path, upload, or public listing."""
import os
import stat
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from starlette.responses import StreamingResponse

ROOT=Path("/var/lib/ai-video-creator/artifacts")
LIMIT=64*1024*1024

def authorized(user, owner):
    try:
        return bool(owner and str(uuid.UUID(owner))==owner and
                    user.get("admin") is True and str(user.get("id"))==owner)
    except (ValueError, TypeError, AttributeError):
        return False

def open_apk(version):
    if type(version) is not int or not 1<=version<=2100000000:
        raise ValueError("version")
    # Open each directory without following symlinks, and verify root ownership.
    fd=os.open("/",os.O_RDONLY|os.O_DIRECTORY)
    try:
        for part in ROOT.parts[1:]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
            st=os.fstat(fd)
            if st.st_uid!=0 or st.st_mode&0o022:
                raise ValueError("directory")
        f=os.open("avc-"+str(version)+".apk",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            st=os.fstat(f)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o027 or st.st_nlink!=1 or not 0<st.st_size<=LIMIT:
                raise ValueError("artifact")
            stream=os.fdopen(f,"rb")
            f=None
            return stream,st.st_size
        finally:
            if f is not None:os.close(f)
    finally:os.close(fd)

def make_router(account):
    router=APIRouter()
    @router.get("/api/android/releases/{version}")
    def download(version:int,user=Depends(account)):
        if not authorized(user,os.getenv("AVC_ANDROID_RELEASE_OWNER")):
            raise HTTPException(404,"artifact_not_found")
        try:
            stream,size=open_apk(version)
        except (OSError,ValueError):
            raise HTTPException(404,"artifact_not_found") from None
        def chunks():
            with stream:
                for data in iter(lambda:stream.read(65536),b""):
                    yield data
        return StreamingResponse(chunks(),media_type="application/vnd.android.package-archive",headers={
            "Content-Length":str(size),"Cache-Control":"no-store",
            "X-Content-Type-Options":"nosniff",
            "Content-Disposition":f'attachment; filename="avc-{version}.apk"'})
    return router
