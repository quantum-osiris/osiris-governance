"""WP-02 adversarial tests: strict, shared semantic validation for osiris.sync.v1.

Every tamper below produces a line that is valid canonical JSON with a correct hash chain,
so the only thing that can reject it is semantic validation on replay.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List

import pytest

from osiris_governance.alpha_beta_sync import (
    ALLOWED_COMPLETION_OPERATIONS,
    AlphaOfflineQueue,
    DataClass,
    LocalAlphaReceipt,
    NODE_ALPHA,
    NODE_BETA,
    SyncLedger,
    SyncOperation,
    TransportKind,
    utc_instant_key,
    verify_sync_ledger,
)
from osiris_governance.canonical import canonical_sha256, canonicalize_json
from osiris_governance.errors import (
    SyncConflictError,
    SyncContractError,
    SyncSchemaMismatchError,
    SyncSecurityViolationError,
    SyncTransactionError,
)

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
DIGEST_C = "sha256:" + "c" * 64
DIGEST_D = "sha256:" + "d" * 64


def _intent(ledger: SyncLedger, run_id: str = "run-1", ts: str = "2026-12-05T10:00:00Z", **over: Any) -> str:
    kwargs: Dict[str, Any] = dict(
        run_id=run_id,
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        data_class=DataClass.ANDROID_PACKAGE,
        artifact_path="builds/app.apk",
        artifact_sha256=DIGEST_A,
        source_revision="abc123",
        build_id="build-1",
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.DEPLOY,
        timestamp_utc=ts,
        expected_result="OK",
    )
    kwargs.update(over)
    _, h = ledger.record_intent(**kwargs)
    return h


def _complete(ledger: SyncLedger, intent_hash: str, run_id: str = "run-1", ts: str = "2026-12-05T10:05:00Z", **over: Any) -> str:
    kwargs: Dict[str, Any] = dict(
        run_id=run_id,
        intent_manifest_hash=intent_hash,
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.COLLECT_EVIDENCE,
        timestamp_utc=ts,
        actual_result="OK",
        exit_status=0,
        device_observation_hash=DIGEST_B,
        log_hash=DIGEST_C,
        receipt_hash=DIGEST_D,
    )
    kwargs.update(over)
    _, h = ledger.append_completion(**kwargs)
    return h


def _valid_ledger_lines() -> List[str]:
    ledger = SyncLedger()
    ih = _intent(ledger)
    _complete(ledger, ih)
    return list(ledger.jsonl_lines())


def _rechain(records: List[Dict[str, Any]]) -> List[str]:
    """Re-serialize records canonically and repair seq/prev_hash/intent binding so only semantics differ."""
    out: List[str] = []
    prev = "sha256:" + "0" * 64
    from osiris_governance.ledger import GENESIS_DIGEST

    prev = GENESIS_DIGEST
    intent_hash_by_run: Dict[str, str] = {}
    for rec in records:
        rec = dict(rec)
        rec["prev_hash"] = prev
        if rec.get("record_type") == "completion" and rec.get("run_id") in intent_hash_by_run:
            rec["intent_manifest_hash"] = intent_hash_by_run[rec["run_id"]]
        line = canonicalize_json(rec).decode("utf-8")
        h = canonical_sha256(line)
        if rec.get("record_type") == "intent":
            intent_hash_by_run[rec["run_id"]] = h
        out.append(line)
        prev = h
    return out


def _tamper(record_index: int, mutate: Callable[[Dict[str, Any]], None]) -> List[str]:
    records = [json.loads(line) for line in _valid_ledger_lines()]
    mutate(records[record_index])
    return _rechain(records)


def test_valid_ledger_round_trips() -> None:
    lines = _valid_ledger_lines()
    assert verify_sync_ledger(lines).startswith("sha256:")
    assert verify_sync_ledger(_rechain([json.loads(line) for line in lines])) == verify_sync_ledger(lines)


# --- Boolean / integer coercion -------------------------------------------------------------

@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_replay_rejects_non_bool_explicit_export_approved(value: Any) -> None:
    lines = _tamper(0, lambda r: r.__setitem__("explicit_export_approved", value))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "STRICT_BOOL_REQUIRED"


@pytest.mark.parametrize("value", ["false", 0, 1, None])
def test_replay_rejects_non_bool_source_dirty(value: Any) -> None:
    lines = _tamper(0, lambda r: r.__setitem__("source_dirty", value))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "STRICT_BOOL_REQUIRED"


def test_replay_rejects_bool_seq() -> None:
    lines = _tamper(0, lambda r: r.__setitem__("seq", True))  # True == 1 in Python
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "SEQ_MISMATCH"


@pytest.mark.parametrize("value", [True, False, "0", None])
def test_replay_rejects_non_int_exit_status(value: Any) -> None:
    lines = _tamper(1, lambda r: r.__setitem__("exit_status", value))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "INVALID_EXIT_STATUS"


def test_replay_rejects_float_exit_status_at_canonical_layer() -> None:
    lines = _valid_ledger_lines()
    assert '"exit_status":0,' in lines[1]
    lines[1] = lines[1].replace('"exit_status":0,', '"exit_status":0.0,')
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "NON_CANONICAL_JSON"


@pytest.mark.parametrize("field", ["source_dirty", "explicit_export_approved"])
@pytest.mark.parametrize("value", [1, 0, "true"])
def test_creation_rejects_non_bool_flags(field: str, value: Any) -> None:
    with pytest.raises(SyncContractError) as ei:
        _intent(SyncLedger(), **{field: value})
    assert ei.value.code == "STRICT_BOOL_REQUIRED"


def test_creation_rejects_bool_exit_status() -> None:
    ledger = SyncLedger()
    ih = _intent(ledger)
    with pytest.raises(SyncContractError) as ei:
        _complete(ledger, ih, exit_status=True)
    assert ei.value.code == "INVALID_EXIT_STATUS"


# --- Exact schema / enums ------------------------------------------------------------------

def test_replay_rejects_extra_field() -> None:
    lines = _tamper(0, lambda r: r.__setitem__("approved_by", "anyone"))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "SCHEMA_FIELD_MISMATCH"


def test_replay_rejects_missing_field() -> None:
    lines = _tamper(1, lambda r: r.pop("log_hash"))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "SCHEMA_FIELD_MISMATCH"


@pytest.mark.parametrize("field,value", [("transport", "carrier-pigeon"), ("operation", "DEPLOY"), ("data_class", 7)])
def test_replay_rejects_unknown_enum(field: str, value: Any) -> None:
    lines = _tamper(0, lambda r: r.__setitem__(field, value))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "UNKNOWN_ENUM_VALUE"


def test_replay_rejects_non_string_schema() -> None:
    lines = _tamper(0, lambda r: r.__setitem__("schema", ["osiris.sync.v1"]))
    with pytest.raises(SyncSchemaMismatchError):
        verify_sync_ledger(lines)


def test_replay_rejects_completion_direction_violation() -> None:
    lines = _tamper(1, lambda r: r.update(source_node=NODE_BETA, target_node=NODE_ALPHA))
    with pytest.raises(SyncSecurityViolationError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "AUTHORITY_DIRECTION_VIOLATION"


def test_replay_rejects_unrecognized_completion_transport() -> None:
    lines = _tamper(1, lambda r: r.__setitem__("transport", TransportKind.UNRECOGNIZED.value))
    with pytest.raises(Exception) as ei:
        verify_sync_ledger(lines)
    assert getattr(ei.value, "code", "") == "UNRECOGNIZED_TRANSPORT_NEW_NODE"


def test_replay_rejects_digest_when_not_dirty() -> None:
    lines = _tamper(0, lambda r: r.__setitem__("dirty_state_digest", DIGEST_B))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "UNEXPECTED_DIRTY_DIGEST"


def test_replay_rejects_empty_source_revision() -> None:
    lines = _tamper(0, lambda r: r.__setitem__("source_revision", "  "))
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "MISSING_SOURCE_REVISION"


# --- Operation transition matrix -----------------------------------------------------------

def test_deploy_to_collect_evidence_is_permitted() -> None:
    assert SyncOperation.COLLECT_EVIDENCE in ALLOWED_COMPLETION_OPERATIONS[SyncOperation.DEPLOY]
    assert SyncOperation.RECONCILE_OFFLINE in ALLOWED_COMPLETION_OPERATIONS[SyncOperation.DEPLOY]


def test_creation_rejects_forbidden_transition() -> None:
    ledger = SyncLedger()
    ih = _intent(ledger)
    with pytest.raises(SyncConflictError) as ei:
        _complete(ledger, ih, operation=SyncOperation.EXPLICIT_EXPORT)
    assert ei.value.code == "OPERATION_TRANSITION_FORBIDDEN"


def test_replay_rejects_forbidden_transition() -> None:
    lines = _tamper(1, lambda r: r.__setitem__("operation", SyncOperation.REGISTER_GENERATED.value))
    with pytest.raises(SyncConflictError) as ei:
        verify_sync_ledger(lines)
    assert ei.value.code == "OPERATION_TRANSITION_FORBIDDEN"


def test_replay_accepts_deploy_then_reconcile_offline() -> None:
    lines = _tamper(1, lambda r: r.__setitem__("operation", SyncOperation.RECONCILE_OFFLINE.value))
    assert verify_sync_ledger(lines).startswith("sha256:")


# --- Chronology ----------------------------------------------------------------------------

def test_fractional_timestamp_ordering_is_chronological() -> None:
    assert utc_instant_key("2026-12-05T10:00:00.5Z") > utc_instant_key("2026-12-05T10:00:00Z")
    assert utc_instant_key("2026-12-05T10:00:00.000000001Z") > utc_instant_key("2026-12-05T10:00:00Z")


def test_creation_rejects_fractional_regression_and_accepts_progression() -> None:
    ledger = SyncLedger()
    ih = _intent(ledger, ts="2026-12-05T10:00:00.5Z")
    with pytest.raises(SyncContractError) as ei:
        _complete(ledger, ih, ts="2026-12-05T10:00:00Z")  # lexically larger, chronologically earlier
    assert ei.value.code == "TIMESTAMP_REGRESSION"
    _complete(ledger, ih, ts="2026-12-05T10:00:01Z")
    assert verify_sync_ledger(ledger.jsonl_lines()) == ledger.latest_hash


def test_replay_rejects_fractional_regression() -> None:
    def mutate(records: List[Dict[str, Any]]) -> None:
        records[0]["timestamp_utc"] = "2026-12-05T10:00:00.5Z"
        records[1]["timestamp_utc"] = "2026-12-05T10:00:00Z"

    records = [json.loads(line) for line in _valid_ledger_lines()]
    mutate(records)
    with pytest.raises(SyncContractError) as ei:
        verify_sync_ledger(_rechain(records))
    assert ei.value.code == "TIMESTAMP_REGRESSION"


# --- Creation/replay parity ------------------------------------------------------------------

def test_replay_reconstruction_through_creation_api_matches() -> None:
    """A verified ledger re-fed through record_intent/append_completion reproduces the same tail."""
    lines = _valid_ledger_lines()
    rebuilt = SyncLedger()
    for line in lines:
        rec = json.loads(line)
        if rec["record_type"] == "intent":
            _intent(rebuilt, run_id=rec["run_id"], ts=rec["timestamp_utc"])
        else:
            _complete(rebuilt, rec["intent_manifest_hash"], run_id=rec["run_id"], ts=rec["timestamp_utc"])
    assert rebuilt.latest_hash == verify_sync_ledger(lines)


# --- Offline receipt manifest identity -------------------------------------------------------

def _authorized_queue(ledger: SyncLedger) -> tuple[AlphaOfflineQueue, str]:
    ih = _intent(ledger)
    intent = ledger.intent_for_hash(ih)
    assert intent is not None
    return AlphaOfflineQueue({ih: intent}), ih


def test_offline_receipt_reconciles_when_identity_matches() -> None:
    ledger = SyncLedger()
    queue, ih = _authorized_queue(ledger)
    queue.record_offline_execution(
        intent_manifest_hash=ih, installed_artifact_sha256=DIGEST_A, exit_status=0, actual_result="OK",
        device_observation_hash=DIGEST_B, log_hash=DIGEST_C, executed_at_utc="2026-12-05T10:01:00Z",
    )
    hashes = queue.reconcile_to_beta(ledger, transport=TransportKind.ADB_USB, reconciled_at_utc="2026-12-05T10:02:00Z")
    assert len(hashes) == 1 and queue.pending_count == 0
    assert verify_sync_ledger(ledger.jsonl_lines()) == ledger.latest_hash


def test_offline_receipt_with_foreign_manifest_is_rejected_and_kept_queued() -> None:
    alpha_view = SyncLedger()
    queue, ih = _authorized_queue(alpha_view)
    queue.record_offline_execution(
        intent_manifest_hash=ih, installed_artifact_sha256=DIGEST_A, exit_status=0, actual_result="OK",
        device_observation_hash=DIGEST_B, log_hash=DIGEST_C, executed_at_utc="2026-12-05T10:01:00Z",
    )
    beta = SyncLedger()
    _intent(beta, artifact_sha256=DIGEST_D, build_id="build-other")  # same run_id, different manifest
    with pytest.raises(SyncConflictError) as ei:
        queue.reconcile_to_beta(beta, transport=TransportKind.ADB_USB, reconciled_at_utc="2026-12-05T10:02:00Z")
    assert ei.value.code == "RECEIPT_MANIFEST_MISMATCH"
    assert queue.pending_count == 1  # evidence is never dropped on rejection


def test_offline_receipt_artifact_mismatch_is_rejected() -> None:
    ledger = SyncLedger()
    queue, ih = _authorized_queue(ledger)
    forged = LocalAlphaReceipt(
        run_id="run-1", intent_manifest_hash=ih, artifact_sha256=DIGEST_D, exit_status=0, actual_result="OK",
        device_observation_hash=DIGEST_B, log_hash=DIGEST_C, executed_at_utc="2026-12-05T10:01:00Z",
    )
    queue._queued_receipts.append(forged)  # simulate a tampered on-device queue entry
    with pytest.raises(SyncTransactionError) as ei:
        queue.reconcile_to_beta(ledger, transport=TransportKind.ADB_USB, reconciled_at_utc="2026-12-05T10:02:00Z")
    assert ei.value.code == "RECEIPT_ARTIFACT_MISMATCH"


@pytest.mark.parametrize("value", [True, "0", 0.0])
def test_offline_execution_rejects_non_int_exit_status(value: Any) -> None:
    ledger = SyncLedger()
    queue, ih = _authorized_queue(ledger)
    with pytest.raises(SyncContractError) as ei:
        queue.record_offline_execution(
            intent_manifest_hash=ih, installed_artifact_sha256=DIGEST_A, exit_status=value, actual_result="OK",
            device_observation_hash=DIGEST_B, log_hash=DIGEST_C, executed_at_utc="2026-12-05T10:01:00Z",
        )
    assert ei.value.code == "INVALID_EXIT_STATUS"
