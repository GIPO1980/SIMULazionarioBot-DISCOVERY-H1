"""Fail-closed orchestration for the six-stage H1 → MEGA → scanner campaign.

This module is deliberately side-effect free with respect to market data and
MEGA. Concrete stage adapters must be supplied by the application after their
contracts and tests exist. No default adapter is provided.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from contextlib import contextmanager

PIPELINE_VERSION = "1.0.0"
STAGES = (
    "CATALOG_RECONCILIATION",
    "IDENTITY_AND_H1_GATE",
    "MEGA_PREFLIGHT",
    "H1_PROGRESSIVE_ACQUISITION",
    "ARCHIVE_AND_MANIFEST_VERIFICATION",
    "SCANNER_FIRST_CYCLE",
)
ZERO_HASH = "0" * 64


class PipelineError(RuntimeError):
    """Invalid pipeline state, journal integrity, or stage transition."""


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class StageResult:
    status: str
    evidence: Mapping[str, Any] = field(default_factory=dict)
    reason: str | None = None

    def validate(self) -> None:
        if self.status not in {"PASS", "BLOCKED"}:
            raise PipelineError("stage_status_must_be_PASS_or_BLOCKED")
        if not isinstance(self.evidence, Mapping):
            raise PipelineError("stage_evidence_must_be_mapping")
        # Evidence must be JSON-safe and finite before it enters the journal.
        _canonical(dict(self.evidence))


StageHandler = Callable[[], StageResult]


@dataclass(frozen=True)
class StageSpec:
    name: str
    handler: StageHandler


def read_journal(path: str | Path) -> list[dict[str, Any]]:
    """Read and verify the append-only, SHA-256 chained pipeline journal."""
    file = Path(path)
    if not file.exists():
        return []
    rows: list[dict[str, Any]] = []
    previous = ZERO_HASH
    with file.open("r", encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.endswith("\n"):
                raise PipelineError(f"incomplete_journal_line:{line_no}")
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise PipelineError(f"invalid_journal_json:{line_no}") from exc
            if not isinstance(row, dict) or row.get("previous_hash") != previous:
                raise PipelineError(f"broken_journal_chain:{line_no}")
            supplied = row.get("record_hash")
            body = {k: v for k, v in row.items() if k != "record_hash"}
            if supplied != _sha(body):
                raise PipelineError(f"invalid_journal_hash:{line_no}")
            previous = supplied
            rows.append(row)
    return rows


def _append_journal(path: str | Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    rows = read_journal(file)
    previous = rows[-1]["record_hash"] if rows else ZERO_HASH
    body = {**dict(payload), "previous_hash": previous}
    row = {**body, "record_hash": _sha(body)}
    # Single-writer contract: the pipeline runner must not be started twice.
    with file.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(_canonical(row) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return row


def _latest_stage_states(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    latest: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        if row.get("record_type") == "STAGE":
            latest[str(row.get("stage"))] = row
    return latest


@contextmanager
def _exclusive_run_lock(journal_path: Path):
    """Prevent two campaign runners from writing the same journal at once."""
    lock_path = journal_path.with_suffix(journal_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+")
    try:
        try:
            import fcntl
        except ImportError as exc:  # Fail closed on unsupported platforms.
            raise PipelineError("exclusive_file_lock_unavailable") from exc
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PipelineError("another_pipeline_runner_is_active") from exc
        yield
    finally:
        try:
            if "fcntl" in locals():
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


class H1Pipeline:
    """Runs stages strictly in order; a failed/missing gate stops the campaign."""

    def __init__(
        self,
        *,
        journal_path: str | Path,
        stages: Sequence[StageSpec],
        run_id: str,
        catalog_fingerprint: str,
        allow_market_acquisition: bool = False,
    ) -> None:
        names = tuple(stage.name for stage in stages)
        if names != STAGES:
            raise PipelineError("all_six_stages_must_be_registered_in_canonical_order")
        if not run_id.strip():
            raise PipelineError("run_id_required")
        if len(catalog_fingerprint) != 64 or any(
            c not in "0123456789abcdef" for c in catalog_fingerprint.lower()
        ):
            raise PipelineError("catalog_fingerprint_must_be_sha256")
        self.journal_path = Path(journal_path)
        self.stages = tuple(stages)
        self.run_id = run_id
        self.catalog_fingerprint = catalog_fingerprint.lower()
        self.allow_market_acquisition = bool(allow_market_acquisition)

    def run(self) -> dict[str, Any]:
        with _exclusive_run_lock(self.journal_path):
            return self._run_locked()

    def _run_locked(self) -> dict[str, Any]:
        rows = read_journal(self.journal_path)
        prior = _latest_stage_states(rows)
        completed: list[str] = []

        for index, spec in enumerate(self.stages):
            name = spec.name
            previous_names = STAGES[:index]
            for required in previous_names:
                state = prior.get(required)
                if not state or state.get("status") != "PASS":
                    return {
                        "status": "BLOCKED",
                        "blocked_at": name,
                        "reason": f"upstream_gate_not_passed:{required}",
                        "completed": completed,
                    }

            existing = prior.get(name)
            if existing and existing.get("status") == "PASS":
                if existing.get("run_id") != self.run_id:
                    raise PipelineError(f"stage_already_passed_for_another_run:{name}")
                if existing.get("catalog_fingerprint") != self.catalog_fingerprint:
                    raise PipelineError(f"catalog_fingerprint_changed_after_stage:{name}")
                evidence = existing.get("evidence") or {}
                if name == "IDENTITY_AND_H1_GATE":
                    identity_evidence = evidence.get("identity_and_coverage") or {}
                    expected_identity_sha = identity_evidence.get("identity_report_sha256")
                    if expected_identity_sha:
                        report_value = os.environ.get("H1_IDENTITY_REPORT")
                        database_value = os.environ.get("H1_DATABASE")
                        if not report_value or not database_value:
                            raise PipelineError("identity_report_and_database_paths_required_to_resume")
                        report_path = Path(report_value).expanduser()
                        database_path = Path(database_value).expanduser()
                        if not report_path.is_file() or not database_path.is_file():
                            raise PipelineError("identity_report_or_database_missing_on_resume")
                        actual_identity_sha = hashlib.sha256(report_path.read_bytes()).hexdigest()
                        if actual_identity_sha != expected_identity_sha:
                            raise PipelineError("identity_report_changed_after_identity_gate")
                # Restore downstream hand-off paths when resuming in a fresh process.
                if name == "H1_PROGRESSIVE_ACQUISITION":
                    staging = evidence.get("staging") or {}
                    if staging.get("run_directory"):
                        os.environ["H1_STAGED_RUN_DIRECTORY"] = str(staging["run_directory"])
                        os.environ.pop("H1_ACQUISITION_NOOP", None)
                    elif evidence.get("no_new_acquisition_required") is True:
                        os.environ["H1_ACQUISITION_NOOP"] = "YES"
                elif name == "ARCHIVE_AND_MANIFEST_VERIFICATION":
                    publication = evidence.get("publication") or {}
                    if publication.get("manifest_path"):
                        os.environ["H1_SCANNER_INPUT_MANIFEST"] = str(publication["manifest_path"])
                completed.append(name)
                continue

            if name == "H1_PROGRESSIVE_ACQUISITION" and not self.allow_market_acquisition:
                return {
                    "status": "BLOCKED",
                    "blocked_at": name,
                    "reason": "explicit_market_acquisition_approval_required",
                    "completed": completed,
                }

            try:
                result = spec.handler()
                if not isinstance(result, StageResult):
                    raise PipelineError("handler_must_return_StageResult")
                result.validate()
            except Exception as exc:
                result = StageResult(
                    status="BLOCKED",
                    evidence={"exception_type": type(exc).__name__},
                    reason=f"stage_handler_error:{exc}",
                )

            _append_journal(self.journal_path, {
                "record_type": "STAGE",
                "pipeline_version": PIPELINE_VERSION,
                "run_id": self.run_id,
                "catalog_fingerprint": self.catalog_fingerprint,
                "stage": name,
                "status": result.status,
                "reason": result.reason,
                "evidence": dict(result.evidence),
                "recorded_at_utc": _utc_now(),
            })

            if result.status != "PASS":
                return {
                    "status": "BLOCKED",
                    "blocked_at": name,
                    "reason": result.reason or "stage_gate_failed",
                    "completed": completed,
                }
            completed.append(name)
            # Update in-memory state so the same invocation can progress.
            prior[name] = {"status": "PASS", "run_id": self.run_id,
                           "catalog_fingerprint": self.catalog_fingerprint}

        return {"status": "PASS", "completed": completed, "run_id": self.run_id}


def stage_specs(handlers: Mapping[str, StageHandler]) -> tuple[StageSpec, ...]:
    """Build the canonical stage list; missing handlers fail closed."""
    missing = [name for name in STAGES if name not in handlers]
    extra = sorted(set(handlers) - set(STAGES))
    if missing or extra:
        raise PipelineError(f"stage_handlers_mismatch:missing={missing}:extra={extra}")
    return tuple(StageSpec(name, handlers[name]) for name in STAGES)


def build_default_pipeline(
    *,
    journal_path: str | Path,
    run_id: str,
    catalog_fingerprint: str,
    allow_market_acquisition: bool = False,
) -> H1Pipeline:
    """Construct the campaign with the six concrete repository adapters.

    This is the production entry point: callers do not supply test callbacks.
    Missing external prerequisites are reported by the concrete adapters as
    BLOCKED stage results; no synthetic PASS handlers are installed.
    """
    from H1_pipeline_adapters import build_stage_handlers

    return H1Pipeline(
        journal_path=journal_path,
        stages=stage_specs(build_stage_handlers()),
        run_id=run_id,
        catalog_fingerprint=catalog_fingerprint,
        allow_market_acquisition=allow_market_acquisition,
    )
