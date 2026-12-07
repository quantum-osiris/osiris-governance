"""Durable file-locked persistence adapters for osiris.sync.v1 (R-03 / B13).

Preserves INV-13 by keeping `alpha_beta_sync.py` 100% pure (zero file/process/network I/O)
while confining atomic POSIX file locking (`fcntl.flock`), `os.fsync` durability, truncation
checkpointing, replay-nonce persistence, and offline receipt queue storage to this adapter.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None  # type: ignore[assignment]

from .alpha_beta_sync import (
    DataClass,
    GENESIS_DIGEST,
    LOCAL_RECEIPT_SCHEMA_V1,
    LocalAlphaReceipt,
    NODE_ALPHA,
    NODE_BETA,
    SyncCompletionRecord,
    SyncIntentRecord,
    SyncLedger,
    SyncOperation,
    TransportKind,
    validate_run_id,
    validate_sha256_digest,
    validate_utc_timestamp,
    verify_sync_ledger,
)
from .canonical import canonical_sha256, canonicalize_json, strict_parse_json
from .errors import (
    SchemaValidationError,
    SyncConflictError,
    SyncContractError,
    SyncSecurityViolationError,
    SyncTransactionError,
)

NONCE_STORE_SCHEMA_V1 = "osiris.sync.nonce.v1"
HEAD_CHECKPOINT_SCHEMA_V1 = "osiris.sync.head.v1"
_SAFE_NONCE_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SAFE_SCOPE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _fsync_directory(dir_path: Path) -> None:
    if os.name != "posix":  # pragma: no cover
        return
    try:
        dir_fd = os.open(str(dir_path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _atomic_write_bytes(target: Path, payload: bytes, mode: int = 0o600) -> None:
    """Atomically write `payload` to `target` via fsynced temp file + `os.replace`."""
    if b"\r" in payload:
        raise SyncContractError("CRLF bytes forbidden in durable osiris.sync.v1 store.", code="CRLF_FORBIDDEN")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}"
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp_path), str(target))
    _fsync_directory(target.parent)


@contextmanager
def exclusive_file_lock(lock_path: Path) -> Iterator[None]:
    """Acquire an exclusive advisory lock (`fcntl.flock`) around a critical store transaction."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if _fcntl is not None:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
        yield
    finally:
        try:
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
        finally:
            os.close(fd)


class PersistedNonceStore:
    """Crash-safe, replay-rejecting nonce registry persisted as canonical RFC 8785 JSONL."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._lock_path = self._path.parent / f".{self._path.name}.lock"

    @property
    def path(self) -> Path:
        return self._path

    def _read_records_unlocked(self) -> Tuple[List[str], Dict[Tuple[str, str], str]]:
        if not self._path.exists():
            return [], {}
        raw = self._path.read_bytes()
        if b"\r" in raw:
            raise SyncContractError("CRLF forbidden in nonce store.", code="CRLF_FORBIDDEN")
        if raw and not raw.endswith(b"\n"):
            raise SyncContractError("Partial/unterminated line in nonce store.", code="PARTIAL_WRITE_DETECTED")
        text = raw.decode("utf-8")
        lines = [ln for ln in text.splitlines() if ln]
        seen: Dict[Tuple[str, str], str] = {}
        expected_prev = GENESIS_DIGEST
        for idx, ln in enumerate(lines, 1):
            try:
                obj = strict_parse_json(ln)
            except SchemaValidationError as exc:
                raise SyncContractError(f"Malformed nonce JSON at line {idx}: {exc}", code="NON_CANONICAL_JSON") from exc
            if not isinstance(obj, Mapping) or obj.get("schema") != NONCE_STORE_SCHEMA_V1:
                raise SyncContractError(f"Invalid nonce record schema at line {idx}.", code="SCHEMA_MISMATCH")
            if canonicalize_json(obj).decode("utf-8") != ln:
                raise SyncContractError(f"Non-canonical nonce JSON at line {idx}.", code="NON_CANONICAL_JSON")
            if obj.get("prev_hash") != expected_prev:
                raise SyncSecurityViolationError(
                    f"Nonce store hash chain broken at line {idx}.",
                    code="NONCE_CHAIN_TAMPERED",
                )
            scope = str(obj.get("scope", ""))
            nonce = str(obj.get("nonce", ""))
            ts = str(obj.get("recorded_at_utc", ""))
            validate_utc_timestamp(ts, "recorded_at_utc")
            key = (scope, nonce)
            if key in seen:
                raise SyncSecurityViolationError(
                    f"Duplicate nonce persisted in store: {scope}:{nonce}",
                    code="NONCE_REPLAY_DETECTED",
                )
            seen[key] = ts
            expected_prev = canonical_sha256(ln)
        return lines, seen

    def has_seen(self, scope: str, nonce: str) -> bool:
        with exclusive_file_lock(self._lock_path):
            _, seen = self._read_records_unlocked()
            return (scope, nonce) in seen

    def verify(self) -> int:
        with exclusive_file_lock(self._lock_path):
            lines, _ = self._read_records_unlocked()
            return len(lines)

    def consume_once(self, *, scope: str, nonce: str, recorded_at_utc: str) -> str:
        """Record `(scope, nonce)` atomically or raise `NONCE_REPLAY_DETECTED` if seen before."""
        if not _SAFE_SCOPE_RE.match(scope):
            raise SyncContractError(f"Invalid nonce scope {scope!r}.", code="INVALID_NONCE_SCOPE")
        if not _SAFE_NONCE_RE.match(nonce):
            raise SyncContractError(f"Invalid nonce format {nonce!r}.", code="INVALID_NONCE_FORMAT")
        validate_utc_timestamp(recorded_at_utc, "recorded_at_utc")

        with exclusive_file_lock(self._lock_path):
            lines, seen = self._read_records_unlocked()
            if (scope, nonce) in seen:
                raise SyncSecurityViolationError(
                    f"Replayed nonce rejected for scope {scope!r}: {nonce!r}",
                    code="NONCE_REPLAY_DETECTED",
                )
            prev_hash = canonical_sha256(lines[-1]) if lines else GENESIS_DIGEST
            entry = {
                "nonce": nonce,
                "prev_hash": prev_hash,
                "recorded_at_utc": recorded_at_utc,
                "schema": NONCE_STORE_SCHEMA_V1,
                "scope": scope,
                "seq": len(lines) + 1,
            }
            canonical_line = canonicalize_json(entry).decode("utf-8")
            new_payload = ("\n".join(lines + [canonical_line]) + "\n").encode("utf-8")
            _atomic_write_bytes(self._path, new_payload)
            return canonical_sha256(canonical_line)


class DurableSyncLedgerStore:
    """File-locked, fsync-durable wrapper around the pure `SyncLedger` (`osiris.sync.v1`)."""

    def __init__(self, ledger_path: Path | str) -> None:
        self._path = Path(ledger_path)
        self._head_path = self._path.parent / f"{self._path.name}.head"
        self._lock_path = self._path.parent / f".{self._path.name}.lock"

    @property
    def path(self) -> Path:
        return self._path

    @property
    def head_path(self) -> Path:
        return self._head_path

    def _load_unlocked(self) -> SyncLedger:
        lines: List[str] = []
        if self._path.exists():
            raw = self._path.read_bytes()
            if b"\r" in raw:
                raise SyncContractError("CRLF line endings are forbidden in osiris.sync.v1 JSONL.", code="CRLF_FORBIDDEN")
            if raw and not raw.endswith(b"\n"):
                raise SyncContractError("Unterminated trailing record in durable sync ledger.", code="PARTIAL_WRITE_DETECTED")
            lines = [ln for ln in raw.decode("utf-8").splitlines() if ln]

        tail_hash = verify_sync_ledger(lines) if lines else GENESIS_DIGEST

        if self._head_path.exists():
            head_raw = self._head_path.read_bytes().decode("utf-8").strip()
            head_obj = strict_parse_json(head_raw)
            if not isinstance(head_obj, Mapping) or head_obj.get("schema") != HEAD_CHECKPOINT_SCHEMA_V1:
                raise SyncContractError("Corrupt sync ledger head checkpoint.", code="INVALID_HEAD_CHECKPOINT")
            expected_count = head_obj.get("entry_count")
            expected_tail = head_obj.get("latest_hash")
            if type(expected_count) is not int or len(lines) < expected_count:
                raise SyncSecurityViolationError(
                    f"Sync ledger truncation detected: disk has {len(lines)} entries, checkpoint expects >= {expected_count}.",
                    code="LEDGER_TRUNCATION_DETECTED",
                )
            if len(lines) == expected_count and tail_hash != expected_tail:
                raise SyncSecurityViolationError(
                    f"Sync ledger head digest mismatch: disk={tail_hash}, checkpoint={expected_tail}.",
                    code="LEDGER_HEAD_MISMATCH",
                )

        ledger = SyncLedger()
        for ln in lines:
            parsed = strict_parse_json(ln)
            assert isinstance(parsed, Mapping)
            if parsed["record_type"] == "intent":
                ledger.record_intent(
                    run_id=parsed["run_id"],
                    source_node=parsed["source_node"],
                    target_node=parsed["target_node"],
                    data_class=DataClass(parsed["data_class"]),
                    artifact_path=parsed["artifact_path"],
                    artifact_sha256=parsed["artifact_sha256"],
                    source_revision=parsed["source_revision"],
                    build_id=parsed["build_id"],
                    transport=TransportKind(parsed["transport"]),
                    operation=SyncOperation(parsed["operation"]),
                    timestamp_utc=parsed["timestamp_utc"],
                    expected_result=parsed["expected_result"],
                    source_dirty=parsed["source_dirty"],
                    dirty_state_digest=parsed["dirty_state_digest"],
                    explicit_export_approved=parsed["explicit_export_approved"],
                )
            else:
                ledger.append_completion(
                    run_id=parsed["run_id"],
                    intent_manifest_hash=parsed["intent_manifest_hash"],
                    transport=TransportKind(parsed["transport"]),
                    operation=SyncOperation(parsed["operation"]),
                    timestamp_utc=parsed["timestamp_utc"],
                    actual_result=parsed["actual_result"],
                    exit_status=parsed["exit_status"],
                    device_observation_hash=parsed["device_observation_hash"],
                    log_hash=parsed["log_hash"],
                    receipt_hash=parsed["receipt_hash"],
                    source_node=parsed["source_node"],
                    target_node=parsed["target_node"],
                )
        return ledger

    def _save_unlocked(self, ledger: SyncLedger) -> None:
        lines = ledger.jsonl_lines()
        payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
        _atomic_write_bytes(self._path, payload)
        head_payload = canonicalize_json(
            {
                "entry_count": ledger.entry_count,
                "latest_hash": ledger.latest_hash,
                "schema": HEAD_CHECKPOINT_SCHEMA_V1,
            }
        ) + b"\n"
        _atomic_write_bytes(self._head_path, head_payload)

    def load(self) -> SyncLedger:
        with exclusive_file_lock(self._lock_path):
            return self._load_unlocked()

    def verify(self) -> Tuple[int, str]:
        with exclusive_file_lock(self._lock_path):
            ledger = self._load_unlocked()
            return ledger.entry_count, ledger.latest_hash

    def record_intent(self, **kwargs: Any) -> Tuple[SyncIntentRecord, str]:
        with exclusive_file_lock(self._lock_path):
            ledger = self._load_unlocked()
            record, digest = ledger.record_intent(**kwargs)
            self._save_unlocked(ledger)
            return record, digest

    def append_completion(self, **kwargs: Any) -> Tuple[SyncCompletionRecord, str]:
        with exclusive_file_lock(self._lock_path):
            ledger = self._load_unlocked()
            record, digest = ledger.append_completion(**kwargs)
            self._save_unlocked(ledger)
            return record, digest


class DurableAlphaQueueStore:
    """Crash-safe offline receipt queue for Node Alpha disconnected execution (`osiris.alpha.receipt.v1`)."""

    def __init__(self, queue_path: Path | str) -> None:
        self._path = Path(queue_path)
        self._lock_path = self._path.parent / f".{self._path.name}.lock"

    @property
    def path(self) -> Path:
        return self._path

    def _load_receipts_unlocked(self) -> List[LocalAlphaReceipt]:
        if not self._path.exists():
            return []
        raw = self._path.read_bytes()
        if b"\r" in raw:
            raise SyncContractError("CRLF forbidden in Alpha offline queue.", code="CRLF_FORBIDDEN")
        if raw and not raw.endswith(b"\n"):
            raise SyncContractError("Unterminated line in Alpha offline queue.", code="PARTIAL_WRITE_DETECTED")
        receipts: List[LocalAlphaReceipt] = []
        for idx, ln in enumerate(raw.decode("utf-8").splitlines(), 1):
            if not ln:
                continue
            obj = strict_parse_json(ln)
            if not isinstance(obj, Mapping) or obj.get("schema") != LOCAL_RECEIPT_SCHEMA_V1:
                raise SyncContractError(f"Invalid Alpha receipt schema at line {idx}.", code="SCHEMA_MISMATCH")
            if canonicalize_json(obj).decode("utf-8") != ln:
                raise SyncContractError(f"Non-canonical Alpha receipt at line {idx}.", code="NON_CANONICAL_JSON")
            receipt = LocalAlphaReceipt(
                run_id=validate_run_id(str(obj["run_id"])),
                intent_manifest_hash=validate_sha256_digest(str(obj["intent_manifest_hash"]), "intent_manifest_hash"),
                artifact_sha256=validate_sha256_digest(str(obj["artifact_sha256"]), "artifact_sha256"),
                exit_status=int(obj["exit_status"]),
                actual_result=str(obj["actual_result"]),
                device_observation_hash=validate_sha256_digest(str(obj["device_observation_hash"]), "device_observation_hash"),
                log_hash=validate_sha256_digest(str(obj["log_hash"]), "log_hash"),
                executed_at_utc=validate_utc_timestamp(str(obj["executed_at_utc"]), "executed_at_utc"),
            )
            receipts.append(receipt)
        return receipts

    def _save_receipts_unlocked(self, receipts: List[LocalAlphaReceipt]) -> None:
        lines = [r.canonical_bytes().decode("utf-8") for r in receipts]
        payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
        _atomic_write_bytes(self._path, payload)

    def pending_receipts(self) -> Tuple[LocalAlphaReceipt, ...]:
        with exclusive_file_lock(self._lock_path):
            return tuple(self._load_receipts_unlocked())

    def enqueue_receipt(self, receipt: LocalAlphaReceipt) -> str:
        with exclusive_file_lock(self._lock_path):
            receipts = self._load_receipts_unlocked()
            digest = receipt.receipt_hash()
            if any(r.run_id == receipt.run_id for r in receipts):
                raise SyncConflictError(
                    f"Duplicate offline receipt for run_id {receipt.run_id!r} in durable queue.",
                    code="DUPLICATE_QUEUED_RECEIPT",
                )
            receipts.append(receipt)
            self._save_receipts_unlocked(receipts)
            return digest

    def reconcile_into_durable_ledger(
        self,
        ledger_store: DurableSyncLedgerStore,
        *,
        transport: TransportKind,
        reconciled_at_utc: str,
    ) -> Tuple[str, ...]:
        """Atomically drain queued Alpha receipts into `ledger_store` and clear committed items."""
        validate_utc_timestamp(reconciled_at_utc, "reconciled_at_utc")
        with exclusive_file_lock(self._lock_path):
            receipts = self._load_receipts_unlocked()
            if not receipts:
                return ()
            committed: List[str] = []
            remaining = list(receipts)
            while remaining:
                rec = remaining[0]
                ledger = ledger_store.load()
                bound_hash = ledger.intent_hash_for_run(rec.run_id)
                if bound_hash is None or bound_hash != rec.intent_manifest_hash:
                    raise SyncConflictError(
                        f"Offline receipt for run {rec.run_id!r} references {rec.intent_manifest_hash}, Beta binds {bound_hash}.",
                        code="RECEIPT_MANIFEST_MISMATCH",
                    )
                bound_intent = ledger.intent_for_hash(bound_hash)
                if bound_intent is None or bound_intent.artifact_sha256 != rec.artifact_sha256:
                    raise SyncTransactionError(
                        f"Offline receipt artifact {rec.artifact_sha256} != authorized artifact.",
                        code="RECEIPT_ARTIFACT_MISMATCH",
                    )
                _, comp_hash = ledger_store.append_completion(
                    run_id=rec.run_id,
                    intent_manifest_hash=rec.intent_manifest_hash,
                    transport=transport,
                    operation=SyncOperation.RECONCILE_OFFLINE,
                    timestamp_utc=reconciled_at_utc,
                    actual_result=rec.actual_result,
                    exit_status=rec.exit_status,
                    device_observation_hash=rec.device_observation_hash,
                    log_hash=rec.log_hash,
                    receipt_hash=rec.receipt_hash(),
                    source_node=NODE_ALPHA,
                    target_node=NODE_BETA,
                )
                committed.append(comp_hash)
                remaining.pop(0)
                self._save_receipts_unlocked(remaining)
            return tuple(committed)
