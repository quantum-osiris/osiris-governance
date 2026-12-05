"""Offline unit and invariant tests for Alpha-Beta Synchronization Contract (osiris.sync.v1)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest
import rfc8785

from osiris_governance.alpha_beta_sync import (
    AlphaOfflineQueue,
    DataClass,
    DeploymentTransaction,
    GIT_REMOTE,
    NODE_ALPHA,
    NODE_BETA,
    ObservedAdbTransport,
    SYNC_BOUNDARY_DIRS,
    SYNC_SCHEMA_V1,
    SyncLedger,
    SyncOperation,
    TRANSACTION_STAGE_ORDER,
    TransportKind,
    check_artifact_conflict,
    classify_adb_endpoint,
    enforce_authority_rule,
    guard_evidence_immutability,
    inspect_alpha_binary,
    resolve_node_alpha_transport,
    validate_schema_version,
    validate_sync_path,
    verify_existing_evidence_hashes,
    verify_sync_ledger,
)
from osiris_governance.canonical import canonical_sha256
from osiris_governance.errors import (
    SyncConflictError,
    SyncContractError,
    SyncIdentityMismatchError,
    SyncQuarantineRequiredError,
    SyncSchemaMismatchError,
    SyncSecurityViolationError,
    SyncTransactionError,
)


DIGEST_A = "sha256:" + ("a" * 64)
DIGEST_B = "sha256:" + ("b" * 64)
DIGEST_C = "sha256:" + ("c" * 64)
DIGEST_D = "sha256:" + ("d" * 64)
DIGEST_DIRTY = "sha256:" + ("e" * 64)


# ---------------------------------------------------------------------------
# Section 1 & Section 9: Authority Model & Core Invariant
# ---------------------------------------------------------------------------

def test_authority_beta_to_alpha_allows_identified_build_and_apk():
    rule_src = enforce_authority_rule(
        data_class=DataClass.SOURCE_CODE_DNALANG,
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        operation=SyncOperation.DEPLOY,
        artifact_sha256=DIGEST_A,
        build_id="build-20261204-001",
    )
    assert rule_src.authority == NODE_BETA

    rule_apk = enforce_authority_rule(
        data_class=DataClass.ANDROID_PACKAGE,
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        operation=SyncOperation.DEPLOY,
        artifact_sha256=DIGEST_A,
        build_id="apk-edge-bridge-0.2.0",
    )
    assert rule_apk.authority == NODE_BETA


def test_authority_rejects_unbuilt_source_and_reverse_code_sync():
    # Source code / DNA-Lang requires build_id ("Deploy only identified build artifacts")
    with pytest.raises(SyncContractError) as exc_unbuilt:
        enforce_authority_rule(
            data_class=DataClass.SOURCE_CODE_DNALANG,
            source_node=NODE_BETA,
            target_node=NODE_ALPHA,
            operation=SyncOperation.DEPLOY,
            artifact_sha256=DIGEST_A,
            build_id="",
        )
    assert exc_unbuilt.value.code == "BUILD_ID_REQUIRED"

    # Alpha -> Beta source code sync is forbidden (Beta is authoritative for engineering state)
    with pytest.raises(SyncSecurityViolationError) as exc_dir:
        enforce_authority_rule(
            data_class=DataClass.SOURCE_CODE_DNALANG,
            source_node=NODE_ALPHA,
            target_node=NODE_BETA,
            operation=SyncOperation.DEPLOY,
            artifact_sha256=DIGEST_A,
            build_id="build-1",
        )
    assert exc_dir.value.code == "AUTHORITY_DIRECTION_VIOLATION"


def test_authority_alpha_to_beta_observations_and_generated_artifacts():
    obs_rule = enforce_authority_rule(
        data_class=DataClass.DEVICE_OBSERVATION,
        source_node=NODE_ALPHA,
        target_node=NODE_BETA,
        operation=SyncOperation.COLLECT_EVIDENCE,
        artifact_sha256=DIGEST_B,
    )
    assert obs_rule.authority == NODE_ALPHA

    # Generated artifact from either producer must be hashed before acceptance into Beta ledger
    gen_rule = enforce_authority_rule(
        data_class=DataClass.GENERATED_ARTIFACT,
        source_node=NODE_ALPHA,
        target_node=NODE_BETA,
        operation=SyncOperation.REGISTER_GENERATED,
        artifact_sha256=DIGEST_C,
    )
    assert gen_rule.authority == "producer"

    with pytest.raises(SyncContractError) as exc_no_hash:
        enforce_authority_rule(
            data_class=DataClass.GENERATED_ARTIFACT,
            source_node=NODE_ALPHA,
            target_node=NODE_BETA,
            operation=SyncOperation.REGISTER_GENERATED,
            artifact_sha256=None,
        )
    assert exc_no_hash.value.code == "HASH_REQUIRED"


def test_authority_blocks_credentials_git_alpha_and_automatic_user_data():
    with pytest.raises(SyncSecurityViolationError) as exc_cred:
        enforce_authority_rule(
            data_class=DataClass.CREDENTIALS_KEYS,
            source_node=NODE_BETA,
            target_node=NODE_ALPHA,
            operation=SyncOperation.DEPLOY,
            artifact_sha256=DIGEST_A,
        )
    assert exc_cred.value.code == "CREDENTIALS_NEVER_SYNC"

    with pytest.raises(SyncSecurityViolationError) as exc_git:
        enforce_authority_rule(
            data_class=DataClass.GIT_REPOSITORY,
            source_node=NODE_BETA,
            target_node=NODE_ALPHA,
            operation=SyncOperation.DEPLOY,
            artifact_sha256=DIGEST_A,
        )
    assert exc_git.value.code == "ALPHA_NOT_CANONICAL_GIT"

    # Git remote <-> Node Beta is allowed
    git_rule = enforce_authority_rule(
        data_class=DataClass.GIT_REPOSITORY,
        source_node=GIT_REMOTE,
        target_node=NODE_BETA,
        operation=SyncOperation.DEPLOY,
        artifact_sha256=DIGEST_A,
    )
    assert git_rule.authority == NODE_BETA

    # User/device data requires explicit export approval
    with pytest.raises(SyncSecurityViolationError) as exc_auto:
        enforce_authority_rule(
            data_class=DataClass.USER_DEVICE_DATA,
            source_node=NODE_ALPHA,
            target_node=NODE_BETA,
            operation=SyncOperation.COLLECT_EVIDENCE,
            artifact_sha256=DIGEST_A,
            explicit_export_approved=False,
        )
    assert exc_auto.value.code == "AUTOMATIC_COLLECTION_FORBIDDEN"

    enforce_authority_rule(
        data_class=DataClass.USER_DEVICE_DATA,
        source_node=NODE_ALPHA,
        target_node=NODE_BETA,
        operation=SyncOperation.EXPLICIT_EXPORT,
        artifact_sha256=DIGEST_A,
        explicit_export_approved=True,
    )


# ---------------------------------------------------------------------------
# Section 2: Connection Policy & Canonical Node Identity Resolution
# ---------------------------------------------------------------------------

def test_dual_adb_transports_resolve_to_single_node_alpha_preferring_usb():
    observed = [
        ObservedAdbTransport(
            endpoint="adb-RFGLA2L296N-B5mE2G._adb-tls-connect._tcp",
            adb_state="device",
            hardware_serial="RFGLA2L296N",
            hardware_model="SM-F971U1",
        ),
        ObservedAdbTransport(
            endpoint="RFGLA2L296N",
            adb_state="device",
            hardware_serial="RFGLA2L296N",
            hardware_model="SM-F971U1",
        ),
    ]
    res = resolve_node_alpha_transport(
        observed,
        expected_serial="RFGLA2L296N",
        expected_model="SM-F971U1",
    )
    assert res.canonical_node == NODE_ALPHA
    assert res.selected_transport == TransportKind.ADB_USB
    assert res.selected_endpoint == "RFGLA2L296N"
    assert len(res.available_transports) == 2


def test_wireless_tls_selected_when_usb_unavailable():
    observed = [
        ObservedAdbTransport(
            endpoint="192.168.1.3:36663",
            adb_state="device",
            hardware_serial="RFGLA2L296N",
            hardware_model="SM-F971U1",
        ),
    ]
    res = resolve_node_alpha_transport(
        observed,
        expected_serial="RFGLA2L296N",
        expected_model="SM-F971U1",
    )
    assert res.selected_transport == TransportKind.ADB_WIRELESS_TLS
    assert res.selected_endpoint == "192.168.1.3:36663"


def test_device_identity_mismatch_and_unrecognized_transport_fail_closed():
    foreign_only = [
        ObservedAdbTransport(
            endpoint="OTHERPHONE99",
            adb_state="device",
            hardware_serial="OTHERPHONE99",
            hardware_model="Pixel-9",
        )
    ]
    with pytest.raises(SyncIdentityMismatchError) as exc_mismatch:
        resolve_node_alpha_transport(foreign_only, expected_serial="RFGLA2L296N")
    assert exc_mismatch.value.code == "DEVICE_IDENTITY_MISMATCH"

    unknown_transport = [
        ObservedAdbTransport(
            endpoint="bluetooth://fold8-custom-tunnel",
            adb_state="device",
            hardware_serial="RFGLA2L296N",
            hardware_model="SM-F971U1",
        )
    ]
    assert classify_adb_endpoint("bluetooth://fold8-custom-tunnel") == TransportKind.UNRECOGNIZED
    with pytest.raises(SyncIdentityMismatchError) as exc_new_node:
        resolve_node_alpha_transport(unknown_transport, expected_serial="RFGLA2L296N")
    assert exc_new_node.value.code == "UNRECOGNIZED_TRANSPORT_NEW_NODE"


def test_network_transport_allowed_only_for_approved_artifact_classes():
    with pytest.raises(SyncSecurityViolationError) as exc_net:
        resolve_node_alpha_transport(
            [],
            expected_serial="RFGLA2L296N",
            allow_network_transport=True,
            data_class=DataClass.ANDROID_PACKAGE,
            approved_network_classes=frozenset({DataClass.RUNTIME_CONFIG}),
        )
    assert exc_net.value.code == "UNAPPROVED_NETWORK_SYNC"

    res = resolve_node_alpha_transport(
        [],
        expected_serial="RFGLA2L296N",
        allow_network_transport=True,
        data_class=DataClass.RUNTIME_CONFIG,
        approved_network_classes=frozenset({DataClass.RUNTIME_CONFIG}),
    )
    assert res.selected_transport == TransportKind.NETWORK_APPROVED


# ---------------------------------------------------------------------------
# Section 3 & Section 4: Transaction, Failover, No-Fallback & RFC 8785 Ledger
# ---------------------------------------------------------------------------

def test_full_deployment_transaction_with_usb_to_tls_failover_and_rfc8785_equivalence():
    ledger = SyncLedger()
    tx = DeploymentTransaction(
        run_id="run-20261204-001",
        data_class=DataClass.ANDROID_PACKAGE,
        artifact_path="builds/osiris-edge-bridge-0.2.0.apk",
        source_revision="9f8e7d6c5b4a32109f8e7d6c5b4a32109f8e7d6c",
        expected_result="exit_status=0",
        source_dirty=True,
        dirty_state_digest=DIGEST_DIRTY,
    )

    tx.mark_build("build-edge-bridge-001")
    tx.mark_test_passed()
    tx.mark_artifact_hashed(DIGEST_A)
    intent_hash = tx.record_manifest(
        ledger,
        transport_hint=TransportKind.ADB_USB,
        timestamp_utc="2026-12-04T22:00:00Z",
    )

    resolution = resolve_node_alpha_transport(
        [
            ObservedAdbTransport("RFGLA2L296N", "device", "RFGLA2L296N", "SM-F971U1"),
            ObservedAdbTransport("adb-RFGLA2L296N-B5mE2G._adb-tls-connect._tcp", "device", "RFGLA2L296N", "SM-F971U1"),
        ],
        expected_serial="RFGLA2L296N",
        expected_model="SM-F971U1",
    )
    assert tx.select_alpha_transport(resolution) == TransportKind.ADB_USB

    # Simulate USB cable drop during deploy -> switches cleanly to Wireless TLS, preserving build_id & hash
    assert tx.failover_transport() == TransportKind.ADB_WIRELESS_TLS
    assert tx.artifact_sha256 == DIGEST_A
    assert tx.build_id == "build-edge-bridge-001"

    tx.mark_deployed()
    tx.verify_installed_artifact(DIGEST_A)
    tx.mark_executed(exit_status=0, actual_result="PASS:18/18")
    tx.mark_evidence_collected()
    tx.hash_results(
        device_observation_hash=DIGEST_B,
        log_hash=DIGEST_C,
        receipt_hash=DIGEST_D,
    )
    comp_hash = tx.return_to_beta(ledger, timestamp_utc="2026-12-04T22:00:12Z")

    assert tx.completed_stages == TRANSACTION_STAGE_ORDER
    assert ledger.entry_count == 2
    assert verify_sync_ledger(ledger.jsonl_lines()) == comp_hash

    # Verify byte-for-byte RFC 8785 equivalence of every ledger line and append-only preservation
    lines = ledger.jsonl_lines()
    intent_obj = json.loads(lines[0])
    comp_obj = json.loads(lines[1])
    assert lines[0].encode("utf-8") == rfc8785.dumps(intent_obj)
    assert lines[1].encode("utf-8") == rfc8785.dumps(comp_obj)
    assert intent_obj["schema"] == SYNC_SCHEMA_V1
    assert comp_obj["intent_manifest_hash"] == intent_hash
    assert comp_obj["prev_hash"] == intent_hash
    assert comp_obj["transport"] == "adb-wireless-tls"


def test_verification_failure_aborts_transaction_with_no_silent_build_fallback():
    ledger = SyncLedger()
    tx = DeploymentTransaction(
        run_id="run-20261204-bad-verify",
        data_class=DataClass.ANDROID_PACKAGE,
        artifact_path="builds/app.apk",
        source_revision="abc1234",
        expected_result="exit_status=0",
    )
    tx.mark_build("build-primary")
    tx.mark_test_passed()
    tx.mark_artifact_hashed(DIGEST_A)
    tx.record_manifest(ledger, transport_hint=TransportKind.ADB_USB, timestamp_utc="2026-12-04T22:01:00Z")
    res = resolve_node_alpha_transport(
        [ObservedAdbTransport("RFGLA2L296N", "device", "RFGLA2L296N", "SM-F971U1")],
        expected_serial="RFGLA2L296N",
    )
    tx.select_alpha_transport(res)
    tx.mark_deployed()

    # Installed hash mismatch -> permanent abort, no fallback to another artifact or stage
    with pytest.raises(SyncTransactionError) as exc_ver:
        tx.verify_installed_artifact(DIGEST_B)
    assert exc_ver.value.code == "VERIFICATION_FAILURE_NO_FALLBACK"
    assert tx.aborted is True

    with pytest.raises(SyncTransactionError) as exc_retry:
        tx.mark_executed(exit_status=0, actual_result="attempted_fallback")
    assert exc_retry.value.code == "TRANSACTION_ABORTED_NO_FALLBACK"


# ---------------------------------------------------------------------------
# Section 5: Fail-Closed Conflict Rules
# ---------------------------------------------------------------------------

def test_conflict_quarantine_dirty_repo_evidence_immutability_and_schema_stop():
    # 1. Same path + different hashes -> CONFLICT
    assert check_artifact_conflict("builds/tool.whl", DIGEST_A, None) == "NEW_ARTIFACT"
    assert check_artifact_conflict("builds/tool.whl", DIGEST_A, DIGEST_A) == "IDEMPOTENT_MATCH"
    with pytest.raises(SyncConflictError) as exc_conf:
        check_artifact_conflict("builds/tool.whl", DIGEST_A, DIGEST_B)
    assert exc_conf.value.code == "PATH_HASH_CONFLICT"

    # 2. Unknown Alpha binary -> QUARANTINE
    assert inspect_alpha_binary("/data/local/tmp/osiris/known.so", DIGEST_A, frozenset({DIGEST_A})) is None
    with pytest.raises(SyncQuarantineRequiredError) as exc_quar:
        inspect_alpha_binary("/data/local/tmp/osiris/rogue.bin", DIGEST_B, frozenset({DIGEST_A}))
    assert exc_quar.value.details["quarantine_relpath"] == f"quarantine/{'b' * 16}/rogue.bin"

    # 3. Dirty Beta repository without recorded dirty_state_digest -> fail closed
    ledger = SyncLedger()
    with pytest.raises(SyncConflictError) as exc_dirty:
        ledger.record_intent(
            run_id="run-dirty-missing",
            source_node=NODE_BETA,
            target_node=NODE_ALPHA,
            data_class=DataClass.RUNTIME_CONFIG,
            artifact_path="deployments/node_alpha/runtime.json",
            artifact_sha256=DIGEST_A,
            source_revision="deadbeef",
            build_id="cfg-1",
            transport=TransportKind.ADB_USB,
            operation=SyncOperation.DEPLOY,
            timestamp_utc="2026-12-04T22:02:00Z",
            expected_result="ok",
            source_dirty=True,
            dirty_state_digest=None,
        )
    assert exc_dirty.value.code == "DIRTY_STATE_UNRECORDED"

    # 4. Device-generated evidence -> never overwrite
    assert guard_evidence_immutability("evidence/node_alpha/run-001/obs.json", already_exists=False)
    with pytest.raises(SyncConflictError) as exc_ovw:
        guard_evidence_immutability("evidence/node_alpha/run-001/obs.json", already_exists=True)
    assert exc_ovw.value.code == "EVIDENCE_OVERWRITE_FORBIDDEN"

    # 5. Existing evidence hash changes -> integrity failure
    with pytest.raises(SyncConflictError) as exc_int:
        verify_existing_evidence_hashes(
            {"evidence/node_alpha/run-001/obs.json": DIGEST_A},
            {"evidence/node_alpha/run-001/obs.json": DIGEST_B},
        )
    assert exc_int.value.code == "EVIDENCE_INTEGRITY_FAILURE"

    # 6. Schema incompatibility -> stop synchronization
    with pytest.raises(SyncSchemaMismatchError):
        validate_schema_version("osiris.sync.v2")


# ---------------------------------------------------------------------------
# Section 6 & Section 7: Security Invariants & Boundary Script CLI
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "forbidden_path",
    [
        ".env",
        "configs/.env.production",
        "keys/node_alpha_private.key",
        "certs/release_signing.jks",
        "vault/master.age",
        "auth/api_token_prod.json",
        "browser/cookies.sqlite",
        "home/.bash_history",
        "/sdcard/DCIM/Camera/IMG_001.jpg",
        "/sdcard/Download/random.apk",
        "/storage/emulated/0/Pictures/screenshot.png",
        "../outside/escape.json",
    ],
)
def test_security_invariants_reject_all_forbidden_paths(forbidden_path: str):
    with pytest.raises(SyncSecurityViolationError):
        validate_sync_path(forbidden_path, allow_alpha_osiris_abs=True)


def test_boundary_init_cli_creates_exact_directory_layout(tmp_path: Path):
    script = Path(__file__).resolve().parent.parent / "scripts" / "alpha_beta_sync.py"
    target_root = tmp_path / "OSIRIS"
    proc = subprocess.run(
        [sys.executable, str(script), "init-boundary", "--root", str(target_root)],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["schema"] == SYNC_SCHEMA_V1
    for rel in SYNC_BOUNDARY_DIRS:
        assert (target_root / rel).is_dir()


# ---------------------------------------------------------------------------
# Section 8: Offline-First Alpha Execution & Reconciliation
# ---------------------------------------------------------------------------

def test_offline_alpha_executes_authorized_workload_and_reconciles_on_reconnect():
    beta_ledger = SyncLedger()
    intent_rec, intent_hash = beta_ledger.record_intent(
        run_id="run-offline-001",
        source_node=NODE_BETA,
        target_node=NODE_ALPHA,
        data_class=DataClass.SOURCE_CODE_DNALANG,
        artifact_path="builds/qec_workload_bundle.tar",
        artifact_sha256=DIGEST_A,
        source_revision="11223344",
        build_id="dnalang-bundle-07",
        transport=TransportKind.ADB_USB,
        operation=SyncOperation.DEPLOY,
        timestamp_utc="2026-12-04T22:05:00Z",
        expected_result="exit_status=0",
    )

    # Connectivity drops after deployment; Alpha executes locally using authorized manifest
    alpha_queue = AlphaOfflineQueue({intent_hash: intent_rec})
    local_receipt = alpha_queue.record_offline_execution(
        intent_manifest_hash=intent_hash,
        installed_artifact_sha256=DIGEST_A,
        exit_status=0,
        actual_result="COMPLETED_OFFLINE",
        device_observation_hash=DIGEST_B,
        log_hash=DIGEST_C,
        executed_at_utc="2026-12-04T22:10:00Z",
    )
    assert alpha_queue.pending_count == 1
    assert local_receipt.canonical_bytes() == rfc8785.dumps(local_receipt.to_canonical_dict())

    # Unauthorized workload is blocked even while offline
    with pytest.raises(SyncSecurityViolationError):
        alpha_queue.record_offline_execution(
            intent_manifest_hash=DIGEST_D,
            installed_artifact_sha256=DIGEST_A,
            exit_status=0,
            actual_result="rogue",
            device_observation_hash=DIGEST_B,
            log_hash=DIGEST_C,
            executed_at_utc="2026-12-04T22:11:00Z",
        )

    # Beta reconnects over Wireless TLS -> queued evidence reconciles cleanly into Beta ledger
    appended = alpha_queue.reconcile_to_beta(
        beta_ledger,
        transport=TransportKind.ADB_WIRELESS_TLS,
        reconciled_at_utc="2026-12-04T22:15:00Z",
    )
    assert len(appended) == 1
    assert alpha_queue.pending_count == 0
    assert beta_ledger.is_run_completed("run-offline-001")
    assert verify_sync_ledger(beta_ledger.jsonl_lines()) == appended[0]
