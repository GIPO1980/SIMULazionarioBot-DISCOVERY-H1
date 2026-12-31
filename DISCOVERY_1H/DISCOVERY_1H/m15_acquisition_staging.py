"""Append-only local staging for validated closed H1 bars; never uploads to MEGA."""
from __future__ import annotations
import csv, gzip, hashlib, io, json, os, re, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from typing import Any, Mapping, Sequence

class StagingError(ValueError): pass
_SHA=re.compile(r"^[0-9a-f]{64}$")

def _canonical(value): return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)

def _exclusive_write(path: Path, payload: bytes) -> bool:
    for parent in path.parents:
        if parent.exists() and parent.is_symlink():
            raise StagingError("staging_parent_must_not_be_symlink:"+str(parent))
    if path.is_symlink():
        raise StagingError("staging_target_must_not_be_symlink:"+str(path))
    path.parent.mkdir(parents=True,exist_ok=True)
    try: fd=os.open(str(path),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        if hashlib.sha256(path.read_bytes()).hexdigest()!=hashlib.sha256(payload).hexdigest():
            raise StagingError("append_only_path_collision_with_different_content:"+str(path))
        return False
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
    except Exception:
        # Keep a partial file as evidence; never unlink or overwrite it.
        raise
    return True

def stage_new_H1_bars(*, listing_id: str, provider_symbol: str, bars: Sequence[Mapping[str,Any]],
                       staging_root: str|Path, run_id: str,
                       existing_bars: Mapping[str,Sequence[float]]|None=None) -> dict[str,Any]:
    if not listing_id.strip() or not provider_symbol.strip() or not run_id.strip():
        raise StagingError("listing_provider_and_run_id_required")
    if not bars: return {"status":"NO_NEW_BARS","written":False,"new_bar_count":0}
    existing=existing_bars or {}
    new=[]; duplicate_count=0
    for bar in bars:
        ts=str(bar.get("timestamp_utc",""))
        values=[float(bar[k]) for k in ("open","high","low","close","volume")]
        if not ts: raise StagingError("bar_timestamp_missing")
        if ts in existing:
            prior=[float(x) for x in existing[ts]]
            if prior!=values: raise StagingError("historical_bar_conflict:"+ts)
            duplicate_count+=1
        else: new.append((ts,*values,bar.get("session_id")))
    if not new: return {"status":"ALREADY_PRESENT","written":False,"new_bar_count":0,"duplicate_count":duplicate_count}
    new.sort(key=lambda x:x[0])
    if len({x[0] for x in new})!=len(new): raise StagingError("duplicate_new_bar_timestamp")
    text=io.StringIO(newline="")
    writer=csv.writer(text,lineterminator="\n")
    writer.writerow(["timestamp_utc","open","high","low","close","volume","session_id"])
    writer.writerows(new)
    compressed=gzip.compress(text.getvalue().encode("utf-8"),mtime=0)
    digest=hashlib.sha256(compressed).hexdigest()
    original_root=Path(staging_root).expanduser()
    if original_root.is_symlink():
        raise StagingError("staging_root_must_not_be_symlink")
    root=original_root.resolve()
    safe_listing=quote(listing_id,safe="-_.")
    if safe_listing in {"",".",".."}:
        raise StagingError("unsafe_listing_id")
    relative=Path("objects")/"H1"/safe_listing/(digest+".csv.gz")
    object_path=root/relative
    created=_exclusive_write(object_path,compressed)
    last_open=datetime.fromisoformat(new[-1][0].replace("Z","+00:00"))
    if last_open.tzinfo is None: raise StagingError("bar_timestamp_must_be_timezone_aware")
    interval_end=(last_open.astimezone(timezone.utc)+timedelta(minutes=15)).isoformat()
    manifest={"schema_version":"1.0","run_id":run_id,"listing_id":listing_id,
      "provider_symbol":provider_symbol,"timeframe":"H1","object_path":str(object_path),
      "content_sha256":digest,"byte_size":len(compressed),"row_count":len(new),
      "interval_start_utc":new[0][0],"interval_end_utc":interval_end,
      "duplicate_existing_bars_skipped":duplicate_count,"append_only":True,
      "mega_uploaded":False}
    manifest_bytes=(_canonical(manifest)+"\n").encode("utf-8")
    manifest_sha=hashlib.sha256(manifest_bytes).hexdigest()
    manifest_path=root/"manifests"/"H1"/safe_listing/(manifest_sha+".json")
    manifest_created=_exclusive_write(manifest_path,manifest_bytes)
    return {"status":"STAGED" if created and manifest_created else "ALREADY_STAGED",
      "written":created,"manifest_written":manifest_created,"object_path":str(object_path),
      "manifest_path":str(manifest_path),"content_sha256":digest,"manifest_sha256":manifest_sha,
      "new_bar_count":len(new),"duplicate_count":duplicate_count,
      "interval_start_utc":new[0][0],"interval_end_utc":interval_end,
      "mega_uploaded":False,"append_only":True}
