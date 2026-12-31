"""Compatibility facade for the independently read-back-gated Market Fabric registrar."""
from __future__ import annotations
import os
from datetime import datetime
from pathlib import Path
from typing import Any

class ManifestImportError(RuntimeError): pass

def import_verified_H1_manifest(manifest_path,database_path,*,readback_evidence,
                                 confirm_import=False,now:datetime|None=None)->dict[str,Any]:
    if confirm_import is not True:
        raise ManifestImportError("explicit_manifest_import_confirmation_required")
    if os.environ.get("H1_ALLOW_MANIFEST_IMPORT")!="YES":
        raise ManifestImportError("H1_ALLOW_MANIFEST_IMPORT_must_be_YES")
    if os.environ.get("H1_ALLOW_MARKET_FABRIC_WRITE")!="YES":
        raise ManifestImportError("H1_ALLOW_MARKET_FABRIC_WRITE_must_be_YES")
    path=Path(manifest_path).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ManifestImportError("verified_remote_manifest_regular_file_required")
    from H1_market_fabric_register import register_verified_H1_objects
    try:
        return register_verified_H1_objects(
            database_path,path,readback_evidence=readback_evidence,
            confirm_write=True,now=now)
    except Exception as exc:
        raise ManifestImportError(type(exc).__name__+":"+str(exc)) from exc
