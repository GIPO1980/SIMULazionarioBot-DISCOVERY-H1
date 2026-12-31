"""Read-only, byte-level SHA-256 verification of existing MEGA objects."""
from __future__ import annotations
import hashlib, json, os, re, shutil, sqlite3, subprocess, tempfile, time, selectors
from pathlib import Path

SHA256_RE=re.compile(r"^[0-9a-f]{64}$")
class RemoteManifestError(ValueError): pass

def _read_remote_sha256(remote_path: str, *, rclone: str, timeout_seconds: int) -> tuple[str,int]:
    digest=hashlib.sha256(); size=0
    with tempfile.TemporaryFile() as err:
        proc=subprocess.Popen([rclone,"cat",remote_path],stdout=subprocess.PIPE,stderr=err)
        selector=selectors.DefaultSelector()
        try:
            assert proc.stdout is not None
            selector.register(proc.stdout,selectors.EVENT_READ)
            deadline=time.monotonic()+timeout_seconds
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:
                    raise RemoteManifestError("remote_object_read_timeout:"+remote_path)
                ready=selector.select(remaining)
                if not ready:
                    raise RemoteManifestError("remote_object_read_timeout:"+remote_path)
                chunk=os.read(proc.stdout.fileno(),1024*1024)
                if not chunk: break
                digest.update(chunk); size+=len(chunk)
            code=proc.wait(timeout=max(1,deadline-time.monotonic()))
        except Exception:
            if proc.poll() is None: proc.kill(); proc.wait()
            raise
        finally:
            selector.close()
        if code:
            err.seek(0); detail=err.read().decode("utf-8","replace")[-2000:]
            raise RemoteManifestError("rclone_cat_failed:"+remote_path+":"+detail)
    return digest.hexdigest(),size

def verify_remote_manifest(manifest_path, *, database_path=None, remote_root="mega:DATA/SIMULAZIONARIO_EVIDENZE_CERTIFICATE",
                           timeout_seconds=1800):
    path=Path(manifest_path).expanduser().resolve()
    if not path.is_file(): raise RemoteManifestError("remote_manifest_file_missing")
    raw=path.read_bytes()
    try: payload=json.loads(raw.decode("utf-8"))
    except Exception as exc: raise RemoteManifestError("remote_manifest_invalid_json") from exc
    if not isinstance(payload,dict) or payload.get("schema_version")!="1.0":
        raise RemoteManifestError("remote_manifest_schema_version_must_be_1_0")
    if payload.get("remote_root")!=remote_root:
        raise RemoteManifestError("remote_manifest_root_mismatch")
    objects=payload.get("objects")
    if not isinstance(objects,list) or not objects:
        raise RemoteManifestError("remote_manifest_objects_must_be_nonempty")
    rclone=shutil.which("rclone")
    if not rclone: raise RemoteManifestError("rclone_not_installed")
    db=None
    if database_path:
        dbpath=Path(database_path).expanduser().resolve()
        if not dbpath.is_file(): raise RemoteManifestError("market_fabric_database_missing")
        db=sqlite3.connect("file:"+str(dbpath)+"?mode=ro",uri=True)
        db.row_factory=sqlite3.Row
        cols={r[1] for r in db.execute("PRAGMA table_info(data_manifests)")}
        required={"manifest_sha256","object_path","content_sha256"}
        if not required.issubset(cols):
            db.close(); raise RemoteManifestError("market_fabric_manifest_columns_missing")
    verified=[]; seen=set()
    try:
        for index,item in enumerate(objects):
            if not isinstance(item,dict): raise RemoteManifestError("manifest_object_entry_invalid:"+str(index))
            remote=item.get("remote_object_path") or item.get("object_path"); expected=item.get("content_sha256","").lower()
            manifest_sha=item.get("manifest_sha256","").lower()
            if not isinstance(remote,str) or not remote.startswith(remote_root+"/") or ".." in Path(remote.split(":",1)[-1]).parts:
                raise RemoteManifestError("remote_object_path_outside_certified_root:"+str(remote))
            if not SHA256_RE.fullmatch(expected) or (manifest_sha and not SHA256_RE.fullmatch(manifest_sha)):
                raise RemoteManifestError("manifest_sha256_invalid:"+str(index))
            if remote in seen: raise RemoteManifestError("duplicate_remote_object_path:"+remote)
            seen.add(remote)
            if db is not None:
                row=db.execute("SELECT object_path,content_sha256 FROM data_manifests WHERE object_path=? AND content_sha256=?",(remote,expected)).fetchone()
                if row is None:
                    raise RemoteManifestError("market_fabric_manifest_mismatch:"+manifest_sha)
            actual,size=_read_remote_sha256(remote,rclone=rclone,timeout_seconds=timeout_seconds)
            if actual!=expected: raise RemoteManifestError("remote_sha256_mismatch:"+remote)
            declared_size=item.get("byte_size")
            if declared_size is not None and int(declared_size)!=size:
                raise RemoteManifestError("remote_byte_size_mismatch:"+remote)
            verified.append({"object_path":remote,"manifest_sha256":manifest_sha,
                             "content_sha256":actual,"byte_size":size,"status":"BYTE_VERIFIED"})
    finally:
        if db is not None: db.close()
    return {"status":"PASS","manifest_path":str(path),
            "manifest_file_sha256":hashlib.sha256(raw).hexdigest(),
            "remote_root":remote_root,"object_count":len(verified),
            "verified_bytes":sum(x["byte_size"] for x in verified),
            "objects":verified,"verification_method":"rclone cat stream + locally recomputed SHA-256",
            "read_only":True,"remote_write_performed":False}

