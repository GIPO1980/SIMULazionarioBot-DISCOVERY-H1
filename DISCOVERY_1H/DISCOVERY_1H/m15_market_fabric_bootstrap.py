"""Explicitly gated local Market Fabric v2 schema bootstrap.

Existing database files are never repaired, migrated, replaced or modified.
Creation is permitted only for a missing path with both an explicit function
argument and H1_ALLOW_DB_CREATE=YES.
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Any

class DatabaseBootstrapError(RuntimeError): pass

def bootstrap_market_fabric(database_path: str|Path, *, confirm_create: bool=False) -> dict[str,Any]:
    original=Path(database_path).expanduser()
    if original.is_symlink(): raise DatabaseBootstrapError("database_path_must_not_be_symlink")
    target=original.resolve()
    from market_fabric_v2.storage_schema import initialize_database,verify_database
    if target.exists():
        if not target.is_file(): raise DatabaseBootstrapError("database_path_exists_and_is_not_regular_file")
        try:
            verification=verify_database(target)
            valid=bool(verification.get("valid"))
            detail=None
        except Exception as exc:
            verification={"valid":False,"error_type":type(exc).__name__,"detail":str(exc)}
            valid=False
            detail=str(exc)
        return {"status":"EXISTING_VALID" if valid else "EXISTING_INVALID_NO_REPAIR",
                "database_path":str(target),"verification":verification,"detail":detail,
                "database_created":False,"database_modified":False}
    if confirm_create is not True:
        raise DatabaseBootstrapError("explicit_database_creation_confirmation_required")
    if os.environ.get("H1_ALLOW_DB_CREATE")!="YES":
        raise DatabaseBootstrapError("H1_ALLOW_DB_CREATE_must_be_YES")
    target.parent.mkdir(parents=True,exist_ok=True)
    # Re-check immediately before initialization to avoid clobbering a raced file.
    if target.exists() or target.is_symlink():
        raise DatabaseBootstrapError("database_path_appeared_during_preflight")
    # Reserve the absent path atomically so a race cannot make us modify an
    # unrelated database that appears after the preflight.
    try:
        fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
        os.close(fd)
    except FileExistsError as exc:
        raise DatabaseBootstrapError("database_path_appeared_during_preflight") from exc
    from datetime import datetime,timezone
    initialized=initialize_database(target,installed_at=datetime.now(timezone.utc).isoformat())
    verification=verify_database(target)
    if not verification.get("valid"):
        raise DatabaseBootstrapError("new_database_failed_schema_verification")
    return {"status":"CREATED_AND_VERIFIED","database_path":str(target),
            "initialization":initialized,"verification":verification,
            "database_created":True,"catalog_imported":False,
            "identity_certified":False,"market_data_downloaded":False,"mega_written":False}
