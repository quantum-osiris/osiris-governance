"""R-03 / B13 tests for durable file-locked osiris.sync.v1 storage adapters."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import pytest

from osiris_governance.alpha_beta_sync import (
    DataClass,
    LocalAlphaReceipt,
    NODE_ALPHA,
    NODE_BETA,
    SyncOperation,
    TransportKind,
    verify_sync_ledger,
)
from osiris_governance.alpha_beta_sync_store import (
    DurableAlphaQueueStore,
    DurableSyncLedgerStore,
    PersistedNonceStore,
)
from osiris_governance.errors import SyncSecurityViolationError


def _sha(ch: str) -> str:
    return "sha256:" + (ch * 64)


def _concurrent_worker_append(args: tuple[str, int]) -> str:
    ledger_path_str, idx = args
    store = DurableSyncLedgerStore(Path(ledger_path_str))
    # Use identical valid UTC timestamp so any ordering satisfies monotonic >= chronology
    _, digest = store.record_intent(
        run_id=f"run-concurrent-{idx:03d}",
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        data_class=DataClass.SOURCE_CODE_DNALANG,
        artifact_path=f"deployments/node_alpha/pkg_{idx:03d}.dna",
        artifact_sha256=_sha(f"{idx % 10}"),
        source_revision="44018a08ec344d04b68452290f0c21d3a5c09dd1",
        build_id=f"build-{idx:03d}",
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.DEPLOY,
        timestamp_utc="2026-12-07T12:00:00Z",
        expected_result="STAGE_OK",
    )
    return digest


def test_persisted_nonce_store_rejects_replay_across_restarts(tmp_path: Path) -> None:
    nonce_file = tmp_path / "nonces.jsonl"
    store1 = PersistedNonceStore(nonce_file)
    h1 = store1.consume_once(scope="edge_bridge", nonce="nonce-00000001", recorded_at_utc="2026-12-07T12:00:00Z")
    assert h1.startswith("sha256:")
    assert store1.has_seen("edge_bridge", "nonce-00000001") is True

    # Simulate daemon restart with fresh instance reading from disk
    store2 = PersistedNonceStore(nonce_file)
    assert store2.verify() == 1
    with pytest.raises(SyncSecurityViolationError) as exc:
        store2.consume_once(scope="edge_bridge", nonce="nonce-00000001", recorded_at_utc="2026-12-07T12:01:00Z")
    assert exc.value.code == "NONCE_REPLAY_DETECTED"


def test_durable_ledger_roundtrip_and_truncation_detection(tmp_path: Path) -> None:
    ledger_path = tmp_path / "sync_ledger.jsonl"
    store = DurableSyncLedgerStore(ledger_path)
    _, intent_hash = store.record_intent(
        run_id="run-durable-001",
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        data_class=DataClass.ANDROID_PACKAGE,
        artifact_path="deployments/node_alpha/nexus_ime.apk",
        artifact_sha256=_sha("a"),
        source_revision="4022c2cfe69f23b42c56e310caace5e694e059ed",
        build_id="apk-v2",
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.DEPLOY,
        timestamp_utc="2026-12-07T12:00:00Z",
        expected_result="SIGNER_MATCH_INSTALLED",
    )
    store.append_completion(
        run_id="run-durable-001",
        intent_manifest_hash=intent_hash,
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.COLLECT_EVIDENCE,
        timestamp_utc="2026-12-07T12:00:05Z",
        actual_result="SIGNER_MATCH_INSTALLED",
        exit_status=0,
        device_observation_hash=_sha("b"),
        log_hash=_sha("c"),
        receipt_hash=_sha("d"),
    )

    reloaded = DurableSyncLedgerStore(ledger_path)
    count, tail = reloaded.verify()
    assert count == 2
    assert tail == verify_sync_ledger(ledger_path.read_text("utf-8").splitlines())

    # Simulate attacker truncating the completion line while .head checkpoint remains intact
    first_line = ledger_path.read_text("utf-8").splitlines()[0] + "\n"
    ledger_path.write_bytes(first_line.encode("utf-8"))
    with pytest.raises(SyncSecurityViolationError) as exc:
        reloaded.verify()
    assert exc.value.code == "LEDGER_TRUNCATION_DETECTED"


def test_concurrent_multiprocess_writers_never_fork_sync_ledger(tmp_path: Path) -> None:
    ledger_path = tmp_path / "concurrent_sync.jsonl"
    tasks = [(str(ledger_path), i) for i in range(12)]
    with ProcessPoolExecutor(max_workers=4) as pool:
        digests = list(pool.map(_concurrent_worker_append, tasks))

    assert len(set(digests)) == 12
    store = DurableSyncLedgerStore(ledger_path)
    count, tail = store.verify()
    assert count == 12
    lines = ledger_path.read_text("utf-8").splitlines()
    assert verify_sync_ledger(lines) == tail


def test_durable_alpha_offline_queue_crash_recovery_and_reconcile(tmp_path: Path) -> None:
    ledger_store = DurableSyncLedgerStore(tmp_path / "beta_sync.jsonl")
    _, intent_hash = ledger_store.record_intent(
        run_id="run-offline-01",
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        data_class=DataClass.SOURCE_CODE_DNALANG,
        artifact_path="deployments/node_alpha/bell.dna",
        artifact_sha256=_sha("e"),
        source_revision="44018a08ec344d04b68452290f0c21d3a5c09dd1",
        build_id="b-01",
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.DEPLOY,
        timestamp_utc="2026-12-07T12:10:00Z",
        expected_result="PASS",
    )

    q_path = tmp_path / "alpha_queue.jsonl"
    q1 = DurableAlphaQueueStore(q_path)
    receipt = LocalAlphaReceipt(
        run_id="run-offline-01",
        intent_manifest_hash=intent_hash,
        artifact_sha256=_sha("e"),
        exit_status=0,
        actual_result="PASS",
        device_observation_hash=_sha("1"),
        log_hash=_sha("2"),
        executed_at_utc="2026-12-07T12:11:00Z",
    )
    q1.enqueue_receipt(receipt)

    # Reload queue after simulated restart and reconcile into durable ledger
    q2 = DurableAlphaQueueStore(q_path)
    assert len(q2.pending_receipts()) == 1
    committed = q2.reconcile_into_durable_ledger(
        ledger_store,
        transport=TransportKind.ADB_USB,
        reconciled_at_utc="2026-12-07T12:12:00Z",
    )
    assert len(committed) == 1
    assert len(q2.pending_receipts()) == 0
    assert ledger_store.load().is_run_completed("run-offline-01") is True
