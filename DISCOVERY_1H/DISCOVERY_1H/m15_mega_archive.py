"""Explicitly gated MEGA publication with independent SHA-256 read-back.

No remote writes occur unless H1_ALLOW_MEGA_UPLOAD=YES. Existing remote
object paths are never overwritten. Every staged object and the final manifest
are read back through rclone cat and hashed independently.
"""
from __future__ import annotations
import hashlib, json, os, re, subprocess, tempfile
from pathlib import Path
from typing import Callable

DEFAULT_REMOTE_ROOT="mega:DATA/SIMULAZIONARIO_EVIDENZE_CERTIFICATE"
MAX_ARCHIVE_BYTES=15_000_000_000

class ArchiveGateError(RuntimeError): pass

def _sha(data: bytes)->str: return hashlib.sha256(data).hexdigest()

def _run(args, *, runner=subprocess.run):
    result=runner(args,text=True,capture_output=True,check=False)
    if result.returncode:
        raise ArchiveGateError("rclone_command_failed:"+ " ".join(args[:3]) + ":" + result.stderr[-1000:])
    return result

def _remote_exists(remote_path, *, runner=subprocess.run):
    result=runner(["rclone","lsf",remote_path],text=True,capture_output=True,check=False)
    if result.returncode==0 and result.stdout.strip():
        return True
    if result.returncode!=0 and "not found" not in result.stderr.lower():
        raise ArchiveGateError("remote_path_probe_failed:"+result.stderr[-500:])
    return False

def _readback_sha(remote_path, *, popen=subprocess.Popen):
    digest=hashlib.sha256()
    with tempfile.TemporaryFile() as err:
        process=popen(["rclone","cat",remote_path],stdout=subprocess.PIPE,stderr=err)
        if process.stdout is None:
            raise ArchiveGateError("remote_readback_stdout_unavailable")
        for chunk in iter(lambda:process.stdout.read(1024*1024),b""):
            digest.update(chunk)
        code=process.wait()
        if code:
            err.seek(0)
            raise ArchiveGateError("remote_readback_failed:"+err.read().decode("utf-8","replace")[-500:])
    return digest.hexdigest()

def publish_and_verify_staged_run(run_directory, *, remote_root=DEFAULT_REMOTE_ROOT,
                                  runner=subprocess.run, popen=subprocess.Popen):
    if os.environ.get("H1_ALLOW_MEGA_UPLOAD")!="YES":
        raise ArchiveGateError("H1_ALLOW_MEGA_UPLOAD_must_be_YES")
    original=Path(run_directory)
    if original.is_symlink():
        raise ArchiveGateError("staged_run_directory_must_not_be_symlink")
    run_dir=original.resolve()
    manifest_path=run_dir/"staged_manifest.jsonl"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ArchiveGateError("staged_manifest_missing_or_unsafe")
    records=[json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not records:
        raise ArchiveGateError("staged_manifest_empty")
    listing_ids=[str(x.get("listing_id","")) for x in records]
    if any(not x for x in listing_ids) or len(set(listing_ids))!=len(listing_ids):
        raise ArchiveGateError("staged_manifest_duplicate_or_missing_listing")
    catalog_hashes={x.get("catalog_sha256") for x in records}
    identity_hashes={x.get("identity_report_sha256") for x in records}
    if len(catalog_hashes)!=1 or len(identity_hashes)!=1:
        raise ArchiveGateError("staged_objects_have_mixed_or_missing_identity_fingerprints")
    catalog_sha=next(iter(catalog_hashes)); identity_sha=next(iter(identity_hashes))
    for label,value in (("catalog",catalog_sha),("identity",identity_sha)):
        if not isinstance(value,str) or len(value)!=64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
            raise ArchiveGateError(label+"_fingerprint_invalid")

    run_name=run_dir.name
    remote_dir=remote_root.rstrip("/")+"/"+run_name
    prepared=[]
    for record in records:
        relative=Path(str(record.get("object_name","")))
        if not record.get("object_name") or relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ArchiveGateError("staged_object_path_escape:"+str(record.get("object_name")))
        candidate=run_dir/relative
        if candidate.is_symlink():
            raise ArchiveGateError("staged_object_must_not_be_symlink:"+str(relative))
        local=candidate.resolve()
        if run_dir not in local.parents or not local.is_file():
            raise ArchiveGateError("staged_object_missing:"+str(relative))
        expected=str(record.get("content_sha256","")).lower()
        object_manifest_sha=str(record.get("manifest_sha256","")).lower()
        if len(expected)!=64 or any(ch not in "0123456789abcdef" for ch in expected):
            raise ArchiveGateError("staged_object_sha256_invalid:"+str(relative))
        if len(object_manifest_sha)!=64 or any(ch not in "0123456789abcdef" for ch in object_manifest_sha):
            raise ArchiveGateError("staged_object_manifest_sha256_invalid:"+str(relative))
        if record.get("timeframe")!="1h" or int(record.get("row_count",0))<=0 or int(record.get("byte_size",0))<=0:
            raise ArchiveGateError("staged_object_metadata_invalid:"+str(relative))
        if not record.get("market_fabric_listing_id") or not record.get("provider"):
            raise ArchiveGateError("staged_object_identity_or_provider_missing:"+str(relative))
        local_sha=hashlib.sha256()
        size=0
        with local.open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""):
                local_sha.update(chunk); size+=len(chunk)
        actual=local_sha.hexdigest()
        if actual!=expected:
            raise ArchiveGateError("local_staged_sha256_mismatch:"+relative.as_posix())
        if size!=int(record.get("byte_size",-1)):
            raise ArchiveGateError("local_staged_byte_size_mismatch:"+relative.as_posix())
        remote=remote_dir+"/"+relative.as_posix()
        exists=_remote_exists(remote,runner=runner)
        remote_sha=None
        if exists:
            remote_sha=_readback_sha(remote,popen=popen)
            if remote_sha!=actual:
                raise ArchiveGateError("remote_object_exists_with_different_sha256:"+remote)
        prepared.append({"record":record,"relative":relative,"local":local,
                         "remote":remote,"remote_parent":remote.rsplit("/",1)[0],
                         "local_sha":actual,"size":size,"exists":exists,"remote_sha":remote_sha})

    additional_bytes=sum(x["size"] for x in prepared if not x["exists"])
    verified=[]
    for item in prepared:
        record=item["record"]
        published_record={k:v for k,v in record.items() if k!="local_object_path"}
        db_manifest_core={
            "manifest_type":"H1_OHLCV","schema_version":"1.0",
            "source_name":str(record["provider"]),"source_url":None,
            "listing_id":str(record["market_fabric_listing_id"]),
            "timeframe":"1h","interval_start_utc":record["interval_start_utc"],
            "interval_end_utc":record["interval_end_utc"],
            "record_count":int(record["row_count"]),"byte_size":item["size"],
            "object_path":item["remote"],"content_sha256":item["local_sha"],"run_id":run_name,
        }
        mf_sha=_sha(json.dumps(db_manifest_core,sort_keys=True,separators=(",",":")).encode())
        verified.append({**published_record,"market_fabric_manifest_sha256":mf_sha,
            "remote_object_path":item["remote"],"remote_readback_sha256":item["local_sha"],
            "verification_status":"VERIFIED"})

    total=sum(x["size"] for x in prepared)
    payload={"schema_version":"1.0","run_id":run_name,"remote_root":remote_root,
             "catalog_sha256":catalog_sha,"identity_report_sha256":identity_sha,
             "object_count":len(verified),"total_bytes":total,"objects":verified,
             "readback_verified":True}
    data=(json.dumps(payload,sort_keys=True,separators=(",",":"))+"\n").encode()
    manifest_sha=_sha(data)
    local_manifest=run_dir/"remote_verified_manifest.json"
    if local_manifest.is_symlink():
        raise ArchiveGateError("local_verified_manifest_must_not_be_symlink")
    if local_manifest.exists() and local_manifest.read_bytes()!=data:
        raise ArchiveGateError("local_verified_manifest_exists_with_different_content")
    remote_manifest=remote_dir+"/remote_verified_manifest.json"
    remote_manifest_exists=_remote_exists(remote_manifest,runner=runner)
    if remote_manifest_exists:
        remote_manifest_sha=_readback_sha(remote_manifest,popen=popen)
        if remote_manifest_sha!=manifest_sha:
            raise ArchiveGateError("remote_manifest_exists_with_different_sha256")
        if any(not x["exists"] for x in prepared):
            raise ArchiveGateError("verified_remote_manifest_references_missing_object")

    listing=_run(["rclone","lsjson",remote_root,"--recursive"],runner=runner)
    try:
        existing=json.loads(listing.stdout or "[]")
        existing_bytes=sum(int(x.get("Size",0)) for x in existing if not x.get("IsDir"))
    except (ValueError,TypeError,json.JSONDecodeError) as exc:
        raise ArchiveGateError("remote_archive_listing_invalid") from exc
    manifest_bytes=0 if remote_manifest_exists else len(data)
    if existing_bytes+additional_bytes+manifest_bytes>MAX_ARCHIVE_BYTES:
        raise ArchiveGateError("archive_would_exceed_15_gib_total_budget")

    if any(not x["exists"] for x in prepared) or not remote_manifest_exists:
        _run(["rclone","mkdir",remote_dir],runner=runner)
    verified_readbacks=[]
    for item in prepared:
        if item["exists"]:
            remote_sha=item["remote_sha"]
            disposition="REUSED_VERIFIED"
        else:
            _run(["rclone","mkdir",item["remote_parent"]],runner=runner)
            _run(["rclone","copyto","--immutable",str(item["local"]),item["remote"]],runner=runner)
            remote_sha=_readback_sha(item["remote"],popen=popen)
            if remote_sha!=item["local_sha"]:
                raise ArchiveGateError("remote_sha256_mismatch:"+item["relative"].as_posix())
            disposition="UPLOADED_AND_VERIFIED"
        verified_readbacks.append({"remote_object_path":item["remote"],
            "content_sha256":item["local_sha"],"remote_readback_sha256":remote_sha,
            "disposition":disposition})

    if not local_manifest.exists():
        fd=os.open(local_manifest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
    if not remote_manifest_exists:
        _run(["rclone","copyto","--immutable",str(local_manifest),remote_manifest],runner=runner)
        remote_manifest_sha=_readback_sha(remote_manifest,popen=popen)
        if remote_manifest_sha!=manifest_sha:
            raise ArchiveGateError("remote_manifest_sha256_mismatch")
    return {"status":"VERIFIED","run_id":run_name,"remote_directory":remote_dir,
            "object_count":len(verified),"total_bytes":total,"objects":verified,
            "manifest_path":str(local_manifest),"manifest_sha256":manifest_sha,
            "remote_manifest_path":remote_manifest,
            "remote_manifest_readback_sha256":remote_manifest_sha,
            "object_readbacks":verified_readbacks,"readback_verified":True}
