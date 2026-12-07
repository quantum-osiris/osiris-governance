"""Alpha-Beta Synchronization Contract (osiris.sync.v1).

Enforces the trust boundary between OSIRIS Node Beta (engineering/control plane) and
Node Alpha (edge execution and measurement plane):

    Code moves toward execution. Evidence moves toward verification. Secrets do not move.
    Beta -> Alpha = intent + executable artifact
    Alpha -> Beta = observation + evidence + receipt

Architectural purity:
- Zero file, subprocess, or network I/O inside this module (INV-13).
- Canonical JSON serialization uses OSIRIS-CANONICAL-JSON-V1 (strict RFC 8785 subset).
- Sync ledgers are append-only SHA-256 hash chains (JSONL); completion records append
  after intent records and never overwrite prior entries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import fnmatch
import posixpath
import re
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from .canonical import canonical_sha256, canonicalize_json, strict_parse_json
from .errors import (
    SchemaValidationError,
    SyncConflictError,
    SyncContractError,
    SyncIdentityMismatchError,
    SyncQuarantineRequiredError,
    SyncSchemaMismatchError,
    SyncSecurityViolationError,
    SyncTransactionError,
)
from .ledger import GENESIS_DIGEST

SYNC_SCHEMA_V1 = "osiris.sync.v1"
LOCAL_RECEIPT_SCHEMA_V1 = "osiris.alpha.receipt.v1"

NODE_ALPHA = "node_alpha"
NODE_BETA = "node_beta"
GIT_REMOTE = "git_remote"

SYNC_BOUNDARY_DIRS: Tuple[str, ...] = (
    "source",
    "builds",
    "manifests",
    "deployments/node_alpha",
    "evidence/node_alpha",
    "receipts",
    "quarantine",
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?Z$")
_TLS_MDNS_RE = re.compile(r"^adb-([A-Za-z0-9]+)-[A-Za-z0-9]+\._adb-tls-connect\._tcp$")
_IPV4_PORT_RE = re.compile(
    r"^(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}:(\d{1,5})$"
)
_USB_SERIAL_RE = re.compile(r"^[A-Za-z0-9]{6,24}$")
_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class DataClass(str, Enum):
    """Governed data classes under the Alpha-Beta authority model (Section 1)."""

    SOURCE_CODE_DNALANG = "source_code_dnalang"
    ANDROID_PACKAGE = "android_package"
    RUNTIME_CONFIG = "runtime_config"
    DEVICE_OBSERVATION = "device_observation"
    LOGS_TEST_RESULTS = "logs_test_results"
    GENERATED_ARTIFACT = "generated_artifact"
    CREDENTIALS_KEYS = "credentials_keys"
    USER_DEVICE_DATA = "user_device_data"
    GIT_REPOSITORY = "git_repository"


class TransportKind(str, Enum):
    """Recognized transport channels between Beta and Alpha (Section 2)."""

    ADB_USB = "adb-usb"
    ADB_WIRELESS_TLS = "adb-wireless-tls"
    NETWORK_APPROVED = "network-approved"
    UNRECOGNIZED = "unrecognized"


class SyncOperation(str, Enum):
    """Permitted synchronization operations (Section 4)."""

    DEPLOY = "deploy"
    COLLECT_EVIDENCE = "collect_evidence"
    REGISTER_GENERATED = "register_generated"
    EXPLICIT_EXPORT = "explicit_export"
    RECONCILE_OFFLINE = "reconcile_offline"


class TransactionStage(str, Enum):
    """Ordered stages of a Beta -> Alpha deployment transaction (Section 3)."""

    BUILD = "BUILD"
    TEST = "TEST"
    HASH_ARTIFACT = "HASH_ARTIFACT"
    RECORD_MANIFEST = "RECORD_MANIFEST"
    SELECT_ALPHA_TRANSPORT = "SELECT_ALPHA_TRANSPORT"
    DEPLOY = "DEPLOY"
    VERIFY_INSTALLED_ARTIFACT = "VERIFY_INSTALLED_ARTIFACT"
    RUN = "RUN"
    COLLECT_EVIDENCE = "COLLECT_EVIDENCE"
    HASH_RESULTS = "HASH_RESULTS"
    RETURN_TO_BETA = "RETURN_TO_BETA"


TRANSACTION_STAGE_ORDER: Tuple[TransactionStage, ...] = (
    TransactionStage.BUILD,
    TransactionStage.TEST,
    TransactionStage.HASH_ARTIFACT,
    TransactionStage.RECORD_MANIFEST,
    TransactionStage.SELECT_ALPHA_TRANSPORT,
    TransactionStage.DEPLOY,
    TransactionStage.VERIFY_INSTALLED_ARTIFACT,
    TransactionStage.RUN,
    TransactionStage.COLLECT_EVIDENCE,
    TransactionStage.HASH_RESULTS,
    TransactionStage.RETURN_TO_BETA,
)


@dataclass(frozen=True)
class AuthorityRule:
    """Authority, direction, and governing rule for one DataClass."""

    data_class: DataClass
    authority: str
    allowed_sources: FrozenSet[str]
    allowed_targets: FrozenSet[str]
    requires_build_identity: bool
    requires_explicit_export: bool
    never_sync: bool
    rule_summary: str


AUTHORITY_MATRIX: Dict[DataClass, AuthorityRule] = {
    DataClass.SOURCE_CODE_DNALANG: AuthorityRule(
        data_class=DataClass.SOURCE_CODE_DNALANG,
        authority=NODE_BETA,
        allowed_sources=frozenset({NODE_BETA}),
        allowed_targets=frozenset({NODE_ALPHA}),
        requires_build_identity=True,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Deploy only identified build artifacts",
    ),
    DataClass.ANDROID_PACKAGE: AuthorityRule(
        data_class=DataClass.ANDROID_PACKAGE,
        authority=NODE_BETA,
        allowed_sources=frozenset({NODE_BETA}),
        allowed_targets=frozenset({NODE_ALPHA}),
        requires_build_identity=True,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Build on Beta; install/test on Alpha",
    ),
    DataClass.RUNTIME_CONFIG: AuthorityRule(
        data_class=DataClass.RUNTIME_CONFIG,
        authority=NODE_BETA,
        allowed_sources=frozenset({NODE_BETA}),
        allowed_targets=frozenset({NODE_ALPHA}),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Sync only approved, non-secret config",
    ),
    DataClass.DEVICE_OBSERVATION: AuthorityRule(
        data_class=DataClass.DEVICE_OBSERVATION,
        authority=NODE_ALPHA,
        allowed_sources=frozenset({NODE_ALPHA}),
        allowed_targets=frozenset({NODE_BETA}),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Preserve as immutable evidence",
    ),
    DataClass.LOGS_TEST_RESULTS: AuthorityRule(
        data_class=DataClass.LOGS_TEST_RESULTS,
        authority=NODE_ALPHA,
        allowed_sources=frozenset({NODE_ALPHA}),
        allowed_targets=frozenset({NODE_BETA}),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Pull into per-run evidence directories",
    ),
    DataClass.GENERATED_ARTIFACT: AuthorityRule(
        data_class=DataClass.GENERATED_ARTIFACT,
        authority="producer",
        allowed_sources=frozenset({NODE_ALPHA, NODE_BETA}),
        allowed_targets=frozenset({NODE_BETA}),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Hash before acceptance into Beta ledger",
    ),
    DataClass.CREDENTIALS_KEYS: AuthorityRule(
        data_class=DataClass.CREDENTIALS_KEYS,
        authority="none",
        allowed_sources=frozenset(),
        allowed_targets=frozenset(),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=True,
        rule_summary="Remain in originating secure store",
    ),
    DataClass.USER_DEVICE_DATA: AuthorityRule(
        data_class=DataClass.USER_DEVICE_DATA,
        authority=NODE_ALPHA,
        allowed_sources=frozenset({NODE_ALPHA}),
        allowed_targets=frozenset({NODE_BETA}),
        requires_build_identity=False,
        requires_explicit_export=True,
        never_sync=False,
        rule_summary="Explicit export only; no automatic collection",
    ),
    DataClass.GIT_REPOSITORY: AuthorityRule(
        data_class=DataClass.GIT_REPOSITORY,
        authority=NODE_BETA,
        allowed_sources=frozenset({GIT_REMOTE, NODE_BETA}),
        allowed_targets=frozenset({GIT_REMOTE, NODE_BETA}),
        requires_build_identity=False,
        requires_explicit_export=False,
        never_sync=False,
        rule_summary="Alpha is not canonical source control",
    ),
}


# ---------------------------------------------------------------------------
# Section 7: Security Invariants (Forbidden Secret / History / Storage Paths)
# ---------------------------------------------------------------------------

FORBIDDEN_BASENAME_GLOBS: Tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.env",
    "apikey*",
    "*api_token*",
    "*auth_token*",
    "*access_token*",
    "*refresh_token*",
    "*secret*",
    "*.pem",
    "*.key",
    "*.jks",
    "*.keystore",
    "*.p12",
    "*.pfx",
    "*.age",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*credential*",
    ".netrc",
    ".git-credentials",
    "cookies.sqlite*",
    "*cookie*",
    "key4.db",
    "login data*",
    ".bash_history",
    ".zsh_history",
    ".sh_history",
    ".python_history",
    "consolehost_history.txt",
)

FORBIDDEN_DIRECTORY_SEGMENTS: FrozenSet[str] = frozenset({
    ".ssh",
    ".gnupg",
    ".aws",
    "vault",
    "secrets",
    "keyrings",
    ".git",
})

FORBIDDEN_PHONE_STORAGE_PREFIXES: Tuple[str, ...] = (
    "/sdcard/dcim",
    "/sdcard/pictures",
    "/sdcard/movies",
    "/sdcard/music",
    "/sdcard/download",
    "/sdcard/documents",
    "/sdcard/whatsapp",
    "/sdcard/android/data",
    "/sdcard/android/media",
    "/storage/emulated/0/dcim",
    "/storage/emulated/0/pictures",
    "/storage/emulated/0/movies",
    "/storage/emulated/0/music",
    "/storage/emulated/0/download",
    "/storage/emulated/0/documents",
    "/storage/emulated/0/whatsapp",
    "/storage/emulated/0/android/data",
    "/storage/emulated/0/android/media",
)


def validate_sha256_digest(digest: str, field_name: str = "digest") -> str:
    """Validates sha256:<64 lowercase hex> digest syntax."""
    if not isinstance(digest, str) or not _DIGEST_RE.match(digest):
        raise SyncContractError(
            f"Field '{field_name}' must match 'sha256:<64 lowercase hex>', got {digest!r}.",
            code="INVALID_SHA256_DIGEST",
        )
    return digest


def validate_utc_timestamp(ts: str, field_name: str = "timestamp_utc") -> str:
    """Validates strict RFC 3339 / ISO-8601 UTC timestamp ending in Z."""
    if not isinstance(ts, str) or not _UTC_ISO_RE.match(ts):
        raise SyncContractError(
            f"Field '{field_name}' must be an ISO-8601 UTC timestamp ending in 'Z', got {ts!r}.",
            code="INVALID_UTC_TIMESTAMP",
        )
    return ts


def validate_run_id(run_id: str) -> str:
    """Validates safe per-run identifier preventing path traversal."""
    if not isinstance(run_id, str) or not _SAFE_RUN_ID_RE.match(run_id) or ".." in run_id:
        raise SyncSecurityViolationError(
            f"Invalid run_id {run_id!r}; must match {_SAFE_RUN_ID_RE.pattern} with no '..'.",
            code="UNSAFE_RUN_ID",
        )
    return run_id


def validate_sync_path(path_str: str, *, allow_alpha_osiris_abs: bool = False) -> str:
    """Enforces Section 7 security invariants and blocks traversal/unrelated phone storage."""
    if not isinstance(path_str, str) or not path_str.strip():
        raise SyncSecurityViolationError(
            "Synchronization path must be a non-empty string.",
            code="EMPTY_SYNC_PATH",
        )
    if "\x00" in path_str or "\\" in path_str:
        raise SyncSecurityViolationError(
            f"Synchronization path {path_str!r} contains forbidden NUL or backslash characters.",
            code="UNSAFE_SYNC_PATH",
        )

    raw_parts = [p for p in path_str.split("/") if p != ""]
    if any(part == ".." for part in raw_parts) or path_str.startswith("~"):
        raise SyncSecurityViolationError(
            f"Path traversal or unexpanded home '~' is forbidden in {path_str!r}.",
            code="PATH_TRAVERSAL_FORBIDDEN",
        )

    lowered_full = posixpath.normpath(path_str).lower()
    for prefix in FORBIDDEN_PHONE_STORAGE_PREFIXES:
        if lowered_full == prefix or lowered_full.startswith(prefix + "/"):
            raise SyncSecurityViolationError(
                f"Path {path_str!r} targets unrelated phone storage ({prefix}); prohibited by Section 7.",
                code="UNRELATED_PHONE_STORAGE_FORBIDDEN",
            )

    if path_str.startswith("/") and not allow_alpha_osiris_abs:
        raise SyncSecurityViolationError(
            f"Manifest artifact path {path_str!r} must be relative to the OSIRIS boundary root.",
            code="ABSOLUTE_PATH_FORBIDDEN",
        )

    for segment in raw_parts[:-1]:
        if segment.lower() in FORBIDDEN_DIRECTORY_SEGMENTS:
            raise SyncSecurityViolationError(
                f"Path {path_str!r} traverses forbidden directory '{segment}'.",
                code="SECRET_DIRECTORY_FORBIDDEN",
            )

    basename_lower = raw_parts[-1].lower() if raw_parts else ""
    if basename_lower in FORBIDDEN_DIRECTORY_SEGMENTS:
        raise SyncSecurityViolationError(
            f"Path {path_str!r} targets forbidden secret/git store '{basename_lower}'.",
            code="SECRET_DIRECTORY_FORBIDDEN",
        )
    for pattern in FORBIDDEN_BASENAME_GLOBS:
        if fnmatch.fnmatch(basename_lower, pattern):
            raise SyncSecurityViolationError(
                f"Path {path_str!r} matches forbidden secret/credential/history pattern '{pattern}'.",
                code="SECRET_FILE_FORBIDDEN",
            )

    return posixpath.normpath(path_str)


# ---------------------------------------------------------------------------
# Section 1 & Section 9: Authority Model & Core Invariant Enforcement
# ---------------------------------------------------------------------------

def enforce_authority_rule(
    *,
    data_class: DataClass,
    source_node: str,
    target_node: str,
    operation: SyncOperation,
    artifact_sha256: Optional[str] = None,
    build_id: Optional[str] = None,
    explicit_export_approved: bool = False,
) -> AuthorityRule:
    """Validates data class authority, direction, hashing, and explicit-export gates."""
    if not isinstance(data_class, DataClass):
        raise SyncContractError(f"Unsupported data_class {data_class!r}.", code="UNKNOWN_DATA_CLASS")

    rule = AUTHORITY_MATRIX[data_class]
    if rule.never_sync:
        raise SyncSecurityViolationError(
            f"Data class '{data_class.value}' is NEVER synchronized ({rule.rule_summary}).",
            code="CREDENTIALS_NEVER_SYNC",
        )

    if data_class == DataClass.GIT_REPOSITORY and (
        source_node == NODE_ALPHA or target_node == NODE_ALPHA
    ):
        raise SyncSecurityViolationError(
            "Node Alpha is not canonical source control; git repositories synchronize only between git_remote and node_beta.",
            code="ALPHA_NOT_CANONICAL_GIT",
        )

    if source_node not in rule.allowed_sources or target_node not in rule.allowed_targets:
        raise SyncSecurityViolationError(
            f"Direction {source_node} -> {target_node} violates authority rule for '{data_class.value}' ({rule.rule_summary}).",
            code="AUTHORITY_DIRECTION_VIOLATION",
        )

    if source_node == target_node:
        raise SyncContractError(
            f"source_node and target_node must differ, got {source_node!r}.",
            code="SELF_SYNC_INVALID",
        )

    if artifact_sha256 is None:
        raise SyncContractError(
            f"Data class '{data_class.value}' requires SHA-256 content digest before synchronization.",
            code="HASH_REQUIRED",
        )
    validate_sha256_digest(artifact_sha256, "artifact_sha256")

    if rule.requires_build_identity and (not isinstance(build_id, str) or not build_id.strip()):
        raise SyncContractError(
            f"Data class '{data_class.value}' requires a non-empty build_id ({rule.rule_summary}).",
            code="BUILD_ID_REQUIRED",
        )

    if rule.requires_explicit_export:
        if not explicit_export_approved or operation != SyncOperation.EXPLICIT_EXPORT:
            raise SyncSecurityViolationError(
                "User/device data on Node Alpha requires explicit_export_approved=True and operation='explicit_export'.",
                code="AUTOMATIC_COLLECTION_FORBIDDEN",
            )

    return rule


# ---------------------------------------------------------------------------
# Section 2: Connection Policy & Canonical Node Alpha Identity Resolution
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ObservedAdbTransport:
    """Single ADB endpoint reported by the host ADB server."""

    endpoint: str
    adb_state: str
    hardware_serial: Optional[str] = None
    hardware_model: Optional[str] = None


@dataclass(frozen=True)
class NodeTransportResolution:
    """Canonical physical node resolution deduplicating USB and Wireless TLS ADB."""

    canonical_node: str
    physical_serial: str
    physical_model: str
    selected_transport: TransportKind
    selected_endpoint: str
    available_transports: Tuple[Tuple[TransportKind, str], ...]
    unrecognized_endpoints: Tuple[str, ...] = field(default_factory=tuple)
    foreign_endpoints: Tuple[str, ...] = field(default_factory=tuple)


def classify_adb_endpoint(endpoint: str) -> TransportKind:
    """Classifies an ADB serial/endpoint into USB, Wireless TLS, or Unrecognized."""
    if not isinstance(endpoint, str) or not endpoint.strip():
        return TransportKind.UNRECOGNIZED
    if _TLS_MDNS_RE.match(endpoint):
        return TransportKind.ADB_WIRELESS_TLS
    ip_match = _IPV4_PORT_RE.match(endpoint)
    if ip_match:
        port = int(ip_match.group(1))
        if 1 <= port <= 65535:
            return TransportKind.ADB_WIRELESS_TLS
        return TransportKind.UNRECOGNIZED
    if _USB_SERIAL_RE.match(endpoint):
        return TransportKind.ADB_USB
    return TransportKind.UNRECOGNIZED


def resolve_node_alpha_transport(
    observed: Sequence[ObservedAdbTransport],
    *,
    expected_serial: str,
    expected_model: Optional[str] = None,
    allow_network_transport: bool = False,
    data_class: Optional[DataClass] = None,
    approved_network_classes: FrozenSet[DataClass] = frozenset(),
) -> NodeTransportResolution:
    """Resolves multiple ADB transports to one canonical node_alpha (USB preferred, TLS fallback).

    Conflict / fail-closed behavior (Sections 2 & 5):
    - Both USB and Wireless TLS endpoints with matching hardware_serial map to one node_alpha.
    - Unrecognized transport strings are isolated as new/unknown nodes and never selected.
    - Online devices whose hardware_serial or hardware_model disagrees with expected_serial/model
      trigger SyncIdentityMismatchError if requested or if node_alpha is absent.
    """
    if not isinstance(expected_serial, str) or not expected_serial.strip():
        raise SyncContractError("expected_serial must be non-empty.", code="INVALID_EXPECTED_SERIAL")

    alpha_usb: List[Tuple[TransportKind, str, str]] = []
    alpha_tls: List[Tuple[TransportKind, str, str]] = []
    unrecognized: List[str] = []
    foreign: List[str] = []

    for item in observed:
        kind = classify_adb_endpoint(item.endpoint)
        if kind == TransportKind.UNRECOGNIZED:
            unrecognized.append(item.endpoint)
            continue
        if item.adb_state != "device":
            continue
        if not item.hardware_serial:
            unrecognized.append(item.endpoint)
            continue
        if item.hardware_serial != expected_serial:
            foreign.append(item.endpoint)
            continue
        if expected_model is not None and item.hardware_model != expected_model:
            raise SyncIdentityMismatchError(
                f"Hardware serial {expected_serial} reported unexpected model {item.hardware_model!r} != {expected_model!r}.",
                code="DEVICE_IDENTITY_MISMATCH",
                details={"endpoint": item.endpoint, "observed_model": item.hardware_model},
            )
        resolved_model = item.hardware_model or (expected_model or "UNKNOWN")
        if kind == TransportKind.ADB_USB:
            alpha_usb.append((kind, item.endpoint, resolved_model))
        else:
            alpha_tls.append((kind, item.endpoint, resolved_model))

    ordered = alpha_usb + alpha_tls
    if ordered:
        chosen_kind, chosen_endpoint, chosen_model = ordered[0]
        return NodeTransportResolution(
            canonical_node=NODE_ALPHA,
            physical_serial=expected_serial,
            physical_model=chosen_model,
            selected_transport=chosen_kind,
            selected_endpoint=chosen_endpoint,
            available_transports=tuple((k, ep) for k, ep, _ in ordered),
            unrecognized_endpoints=tuple(unrecognized),
            foreign_endpoints=tuple(foreign),
        )

    if foreign:
        raise SyncIdentityMismatchError(
            f"Attached ADB device(s) {foreign} do not match expected node_alpha serial {expected_serial!r}.",
            code="DEVICE_IDENTITY_MISMATCH",
            details={"foreign_endpoints": foreign},
        )

    if unrecognized:
        raise SyncIdentityMismatchError(
            f"Unrecognized transport endpoint(s) {unrecognized} must be treated as a new node, not node_alpha.",
            code="UNRECOGNIZED_TRANSPORT_NEW_NODE",
            details={"unrecognized_endpoints": unrecognized},
        )

    if allow_network_transport:
        if data_class is None or data_class not in approved_network_classes:
            raise SyncSecurityViolationError(
                f"Network/cloud synchronization is not approved for data_class={data_class!r}.",
                code="UNAPPROVED_NETWORK_SYNC",
            )
        return NodeTransportResolution(
            canonical_node=NODE_ALPHA,
            physical_serial=expected_serial,
            physical_model=expected_model or "NETWORK_TARGET",
            selected_transport=TransportKind.NETWORK_APPROVED,
            selected_endpoint="network-approved",
            available_transports=((TransportKind.NETWORK_APPROVED, "network-approved"),),
        )

    raise SyncIdentityMismatchError(
        f"No online USB or Wireless TLS ADB transport available for node_alpha ({expected_serial}).",
        code="NODE_ALPHA_OFFLINE",
    )


def switch_transport_on_failure(
    resolution: NodeTransportResolution,
    *,
    failed_endpoint: str,
) -> NodeTransportResolution:
    """Switches USB -> Wireless TLS when a transport failure occurs during deployment (Section 3)."""
    remaining = [
        (kind, ep)
        for kind, ep in resolution.available_transports
        if ep != failed_endpoint and kind in (TransportKind.ADB_USB, TransportKind.ADB_WIRELESS_TLS)
    ]
    if not remaining:
        raise SyncTransactionError(
            f"Transport {failed_endpoint!r} failed and no alternate node_alpha ADB transport is online.",
            code="TRANSPORT_FAILOVER_EXHAUSTED",
        )
    next_kind, next_endpoint = remaining[0]
    return NodeTransportResolution(
        canonical_node=resolution.canonical_node,
        physical_serial=resolution.physical_serial,
        physical_model=resolution.physical_model,
        selected_transport=next_kind,
        selected_endpoint=next_endpoint,
        available_transports=tuple(remaining),
        unrecognized_endpoints=resolution.unrecognized_endpoints,
        foreign_endpoints=resolution.foreign_endpoints,
    )


# ---------------------------------------------------------------------------
# Section 5: Fail-Closed Conflict, Quarantine & Evidence Integrity Rules
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class QuarantineDirective:
    """Quarantine staging directive for an unknown binary discovered on Node Alpha."""

    alpha_path: str
    observed_sha256: str
    quarantine_relpath: str
    reason: str


def validate_schema_version(schema: str) -> str:
    """Stops synchronization immediately on schema incompatibility (Section 5)."""
    if schema != SYNC_SCHEMA_V1:
        raise SyncSchemaMismatchError(
            f"Incompatible synchronization schema {schema!r}; expected {SYNC_SCHEMA_V1!r}.",
            code="SCHEMA_INCOMPATIBLE",
        )
    return schema


def check_artifact_conflict(path_rel: str, incoming_sha256: str, existing_sha256: Optional[str]) -> str:
    """Enforces fail-closed conflict detection: same path + different hashes -> CONFLICT."""
    clean_path = validate_sync_path(path_rel)
    validate_sha256_digest(incoming_sha256, "incoming_sha256")
    if existing_sha256 is None:
        return "NEW_ARTIFACT"
    validate_sha256_digest(existing_sha256, "existing_sha256")
    if incoming_sha256 != existing_sha256:
        raise SyncConflictError(
            f"CONFLICT at {clean_path!r}: incoming={incoming_sha256} != existing={existing_sha256}.",
            code="PATH_HASH_CONFLICT",
            details={"path": clean_path, "incoming_sha256": incoming_sha256, "existing_sha256": existing_sha256},
        )
    return "IDEMPOTENT_MATCH"


def inspect_alpha_binary(
    alpha_path: str,
    observed_sha256: str,
    known_beta_build_digests: FrozenSet[str],
) -> Optional[QuarantineDirective]:
    """Evaluates a binary on Node Alpha; raises SyncQuarantineRequiredError if unknown to Beta."""
    clean_alpha = validate_sync_path(alpha_path, allow_alpha_osiris_abs=True)
    validate_sha256_digest(observed_sha256, "observed_sha256")
    if observed_sha256 in known_beta_build_digests:
        return None
    hex_part = observed_sha256.split(":", 1)[1]
    basename = posixpath.basename(clean_alpha) or "unknown.bin"
    directive = QuarantineDirective(
        alpha_path=clean_alpha,
        observed_sha256=observed_sha256,
        quarantine_relpath=f"quarantine/{hex_part[:16]}/{basename}",
        reason="UNKNOWN_ALPHA_BINARY",
    )
    raise SyncQuarantineRequiredError(
        f"Unknown Alpha binary {clean_alpha!r} ({observed_sha256}) must be quarantined at {directive.quarantine_relpath!r}.",
        code="QUARANTINE_UNKNOWN_ALPHA_BINARY",
        details={
            "alpha_path": directive.alpha_path,
            "observed_sha256": directive.observed_sha256,
            "quarantine_relpath": directive.quarantine_relpath,
        },
    )


def guard_evidence_immutability(evidence_relpath: str, already_exists: bool) -> str:
    """Enforces 'Device-generated evidence -> never overwrite' under evidence/node_alpha/<run-id>/."""
    clean_path = validate_sync_path(evidence_relpath)
    if not clean_path.startswith("evidence/node_alpha/"):
        raise SyncSecurityViolationError(
            f"Evidence path {clean_path!r} must reside under 'evidence/node_alpha/<run-id>/'.",
            code="EVIDENCE_BOUNDARY_VIOLATION",
        )
    if already_exists:
        raise SyncConflictError(
            f"Device-generated evidence {clean_path!r} already exists and must NEVER be overwritten.",
            code="EVIDENCE_OVERWRITE_FORBIDDEN",
            details={"path": clean_path},
        )
    return clean_path


def verify_existing_evidence_hashes(
    recorded_hashes: Mapping[str, str],
    observed_hashes: Mapping[str, str],
) -> None:
    """Enforces 'Existing evidence hash changes -> integrity failure' (Section 5)."""
    for rel_path, expected_digest in sorted(recorded_hashes.items()):
        validate_sha256_digest(expected_digest, f"recorded[{rel_path}]")
        if rel_path not in observed_hashes:
            raise SyncConflictError(
                f"Evidence integrity failure: recorded evidence {rel_path!r} is missing.",
                code="EVIDENCE_INTEGRITY_FAILURE",
                details={"path": rel_path, "expected": expected_digest, "observed": None},
            )
        actual_digest = observed_hashes[rel_path]
        validate_sha256_digest(actual_digest, f"observed[{rel_path}]")
        if actual_digest != expected_digest:
            raise SyncConflictError(
                f"Evidence integrity failure at {rel_path!r}: recorded={expected_digest}, observed={actual_digest}.",
                code="EVIDENCE_INTEGRITY_FAILURE",
                details={"path": rel_path, "expected": expected_digest, "observed": actual_digest},
            )


# ---------------------------------------------------------------------------
# Section 4: Manifest Contract & Append-Only SHA-256 JSONL Ledger
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SyncIntentRecord:
    """Immutable pre-execution synchronization manifest (Section 4)."""

    run_id: str
    seq: int
    prev_hash: str
    source_node: str
    target_node: str
    data_class: DataClass
    artifact_path: str
    artifact_sha256: str
    source_revision: str
    source_dirty: bool
    dirty_state_digest: Optional[str]
    build_id: str
    transport: TransportKind
    operation: SyncOperation
    timestamp_utc: str
    expected_result: str
    explicit_export_approved: bool = False

    def to_canonical_dict(self) -> Dict[str, Any]:
        return {
            "schema": SYNC_SCHEMA_V1,
            "record_type": "intent",
            "seq": self.seq,
            "prev_hash": self.prev_hash,
            "run_id": self.run_id,
            "source_node": self.source_node,
            "target_node": self.target_node,
            "data_class": self.data_class.value,
            "artifact_path": self.artifact_path,
            "artifact_sha256": self.artifact_sha256,
            "source_revision": self.source_revision,
            "source_dirty": self.source_dirty,
            "dirty_state_digest": self.dirty_state_digest,
            "build_id": self.build_id,
            "transport": self.transport.value,
            "operation": self.operation.value,
            "timestamp_utc": self.timestamp_utc,
            "expected_result": self.expected_result,
            "explicit_export_approved": self.explicit_export_approved,
        }

    def canonical_bytes(self) -> bytes:
        return canonicalize_json(self.to_canonical_dict())

    def record_hash(self) -> str:
        return canonical_sha256(self.canonical_bytes())


@dataclass(frozen=True)
class SyncCompletionRecord:
    """Post-execution record appended after intent execution; never overwrites intent (Section 4)."""

    run_id: str
    seq: int
    prev_hash: str
    intent_manifest_hash: str
    source_node: str
    target_node: str
    transport: TransportKind
    operation: SyncOperation
    timestamp_utc: str
    actual_result: str
    exit_status: int
    device_observation_hash: str
    log_hash: str
    receipt_hash: str

    def to_canonical_dict(self) -> Dict[str, Any]:
        return {
            "schema": SYNC_SCHEMA_V1,
            "record_type": "completion",
            "seq": self.seq,
            "prev_hash": self.prev_hash,
            "intent_manifest_hash": self.intent_manifest_hash,
            "run_id": self.run_id,
            "source_node": self.source_node,
            "target_node": self.target_node,
            "transport": self.transport.value,
            "operation": self.operation.value,
            "timestamp_utc": self.timestamp_utc,
            "actual_result": self.actual_result,
            "exit_status": self.exit_status,
            "device_observation_hash": self.device_observation_hash,
            "log_hash": self.log_hash,
            "receipt_hash": self.receipt_hash,
        }

    def canonical_bytes(self) -> bytes:
        return canonicalize_json(self.to_canonical_dict())

    def record_hash(self) -> str:
        return canonical_sha256(self.canonical_bytes())


# ---------------------------------------------------------------------------
# Shared strict semantic validation (WP-02)
#
# Record creation (SyncLedger.record_intent / append_completion) and replay
# (verify_sync_ledger) call the SAME validators, so a ledger line that could not
# have been created can never be accepted on replay, and vice versa. No implicit
# bool/int/str coercion: JSON true/false must be bool, integers must be int (not
# bool), enum fields must be exact strings.
# ---------------------------------------------------------------------------

INTENT_RECORD_FIELDS: FrozenSet[str] = frozenset({
    "schema", "record_type", "seq", "prev_hash", "run_id", "source_node", "target_node",
    "data_class", "artifact_path", "artifact_sha256", "source_revision", "source_dirty",
    "dirty_state_digest", "build_id", "transport", "operation", "timestamp_utc",
    "expected_result", "explicit_export_approved",
})

COMPLETION_RECORD_FIELDS: FrozenSet[str] = frozenset({
    "schema", "record_type", "seq", "prev_hash", "intent_manifest_hash", "run_id",
    "source_node", "target_node", "transport", "operation", "timestamp_utc",
    "actual_result", "exit_status", "device_observation_hash", "log_hash", "receipt_hash",
})

# Permitted intent-operation -> completion-operation transitions. A DEPLOY intent is
# legitimately completed by COLLECT_EVIDENCE (online) or RECONCILE_OFFLINE (queued
# Alpha receipt drained after reconnect). Anything not listed is rejected.
ALLOWED_COMPLETION_OPERATIONS: Mapping[SyncOperation, FrozenSet[SyncOperation]] = {
    SyncOperation.DEPLOY: frozenset({SyncOperation.COLLECT_EVIDENCE, SyncOperation.RECONCILE_OFFLINE}),
    SyncOperation.COLLECT_EVIDENCE: frozenset({SyncOperation.COLLECT_EVIDENCE, SyncOperation.RECONCILE_OFFLINE}),
    SyncOperation.REGISTER_GENERATED: frozenset({SyncOperation.REGISTER_GENERATED}),
    SyncOperation.EXPLICIT_EXPORT: frozenset({SyncOperation.EXPLICIT_EXPORT}),
    SyncOperation.RECONCILE_OFFLINE: frozenset({SyncOperation.RECONCILE_OFFLINE}),
}


def require_strict_bool(value: Any, field_name: str) -> bool:
    """Accepts only real booleans (rejects 0/1, "true"/"false", None)."""
    if type(value) is not bool:
        raise SyncContractError(
            f"Field '{field_name}' must be a JSON boolean, got {type(value).__name__} {value!r}.",
            code="STRICT_BOOL_REQUIRED",
        )
    return value


def require_strict_int(value: Any, field_name: str, *, code: str = "STRICT_INT_REQUIRED") -> int:
    """Accepts only real integers (rejects bool, float, numeric strings)."""
    if type(value) is not int:
        raise SyncContractError(
            f"Field '{field_name}' must be a JSON integer, got {type(value).__name__} {value!r}.",
            code=code,
        )
    return value


def require_nonempty_str(value: Any, field_name: str, *, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SyncContractError(f"Field '{field_name}' must be a non-empty string.", code=code)
    return value


def require_enum(enum_cls: Any, value: Any, field_name: str) -> Any:
    """Exact enum membership from a JSON string (no str() coercion of other types)."""
    if isinstance(value, enum_cls):
        return value
    if not isinstance(value, str):
        raise SyncContractError(
            f"Field '{field_name}' must be a string enum value, got {type(value).__name__}.",
            code="UNKNOWN_ENUM_VALUE",
        )
    try:
        return enum_cls(value)
    except ValueError as exc:
        raise SyncContractError(f"Field '{field_name}' has unknown value {value!r}.", code="UNKNOWN_ENUM_VALUE") from exc


def utc_instant_key(ts: str) -> Tuple[str, int]:
    """Chronological sort key for validated UTC timestamps (exact to the nanosecond).

    Plain string comparison is wrong when fractional precision differs
    (e.g. '...:00.5Z' < '...:00Z' lexically), so seconds and fraction are compared separately.
    """
    validate_utc_timestamp(ts)
    base, _, rest = ts[:-1].partition(".")
    return base, int((rest or "0").ljust(9, "0")[:9])


def require_chronological(previous_ts: Optional[str], ts: str) -> None:
    if previous_ts is not None and utc_instant_key(ts) < utc_instant_key(previous_ts):
        raise SyncContractError(
            f"Ledger timestamp regression: {ts} < {previous_ts}.",
            code="TIMESTAMP_REGRESSION",
        )


def require_exact_fields(record: Mapping[str, Any], expected: FrozenSet[str], record_type: str) -> None:
    keys = set(record.keys())
    missing = sorted(expected - keys)
    extra = sorted(keys - expected)
    if missing or extra:
        raise SyncContractError(
            f"{record_type} record field mismatch: missing={missing} unexpected={extra}.",
            code="SCHEMA_FIELD_MISMATCH",
        )


def validate_operation_transition(intent_operation: SyncOperation, completion_operation: SyncOperation) -> None:
    allowed = ALLOWED_COMPLETION_OPERATIONS.get(intent_operation, frozenset())
    if completion_operation not in allowed:
        raise SyncConflictError(
            f"Completion operation '{completion_operation.value}' is not permitted for intent operation "
            f"'{intent_operation.value}' (allowed: {sorted(o.value for o in allowed)}).",
            code="OPERATION_TRANSITION_FORBIDDEN",
        )


def validate_intent_semantics(
    *,
    source_node: Any,
    target_node: Any,
    data_class: DataClass,
    artifact_path: Any,
    artifact_sha256: Any,
    source_revision: Any,
    build_id: Any,
    transport: TransportKind,
    operation: SyncOperation,
    expected_result: Any,
    source_dirty: Any,
    dirty_state_digest: Any,
    explicit_export_approved: Any,
) -> str:
    """Shared intent rules; returns the normalized artifact path."""
    if not isinstance(artifact_path, str):
        raise SyncSecurityViolationError("artifact_path must be a string.", code="UNSAFE_SYNC_PATH")
    clean_path = validate_sync_path(artifact_path)
    require_strict_bool(source_dirty, "source_dirty")
    require_strict_bool(explicit_export_approved, "explicit_export_approved")
    for name, val in (("source_node", source_node), ("target_node", target_node),
                      ("artifact_sha256", artifact_sha256), ("build_id", build_id)):
        if val is not None and not isinstance(val, str):
            raise SyncContractError(f"Field '{name}' must be a string.", code="STRICT_STR_REQUIRED")

    if transport == TransportKind.UNRECOGNIZED:
        raise SyncIdentityMismatchError(
            "Cannot record intent with an unrecognized transport.",
            code="UNRECOGNIZED_TRANSPORT_NEW_NODE",
        )

    enforce_authority_rule(
        data_class=data_class,
        source_node=source_node,
        target_node=target_node,
        operation=operation,
        artifact_sha256=artifact_sha256,
        build_id=build_id,
        explicit_export_approved=explicit_export_approved,
    )

    require_nonempty_str(source_revision, "source_revision", code="MISSING_SOURCE_REVISION")
    require_nonempty_str(expected_result, "expected_result", code="MISSING_EXPECTED_RESULT")

    # Section 5: Dirty Beta repository -> record dirty state before deployment
    if source_dirty:
        if dirty_state_digest is None:
            raise SyncConflictError(
                "Dirty Beta repository requires dirty_state_digest before deployment (Section 5).",
                code="DIRTY_STATE_UNRECORDED",
            )
        validate_sha256_digest(dirty_state_digest, "dirty_state_digest")
    elif dirty_state_digest is not None:
        raise SyncContractError(
            "dirty_state_digest must be None when source_dirty is False.",
            code="UNEXPECTED_DIRTY_DIGEST",
        )
    return clean_path


def validate_completion_semantics(
    *,
    intent_operation: SyncOperation,
    source_node: Any,
    target_node: Any,
    transport: TransportKind,
    operation: SyncOperation,
    actual_result: Any,
    exit_status: Any,
    intent_manifest_hash: Any,
    device_observation_hash: Any,
    log_hash: Any,
    receipt_hash: Any,
) -> None:
    """Shared completion rules (evidence flows Alpha -> Beta, digests strict, operation transition allowed)."""
    validate_sha256_digest(intent_manifest_hash, "intent_manifest_hash")
    validate_sha256_digest(device_observation_hash, "device_observation_hash")
    validate_sha256_digest(log_hash, "log_hash")
    validate_sha256_digest(receipt_hash, "receipt_hash")
    if source_node != NODE_ALPHA or target_node != NODE_BETA:
        raise SyncSecurityViolationError(
            f"Completion evidence must flow node_alpha -> node_beta, got {source_node} -> {target_node}.",
            code="AUTHORITY_DIRECTION_VIOLATION",
        )
    if transport == TransportKind.UNRECOGNIZED:
        raise SyncIdentityMismatchError(
            "Cannot append completion over an unrecognized transport.",
            code="UNRECOGNIZED_TRANSPORT_NEW_NODE",
        )
    require_strict_int(exit_status, "exit_status", code="INVALID_EXIT_STATUS")
    require_nonempty_str(actual_result, "actual_result", code="MISSING_ACTUAL_RESULT")
    validate_operation_transition(intent_operation, operation)


class SyncLedger:
    """Append-only OSIRIS-CANONICAL-JSON-V1 (RFC 8785) hash-chained ledger for osiris.sync.v1."""

    def __init__(self) -> None:
        self._lines: List[str] = []
        self._latest_hash: str = GENESIS_DIGEST
        self._last_timestamp: Optional[str] = None
        self._intents_by_hash: Dict[str, SyncIntentRecord] = {}
        self._intents_by_run: Dict[str, str] = {}
        self._completed_runs: Dict[str, str] = {}

    @property
    def latest_hash(self) -> str:
        return self._latest_hash

    @property
    def entry_count(self) -> int:
        return len(self._lines)

    def jsonl_lines(self) -> Tuple[str, ...]:
        return tuple(self._lines)

    def intent_hash_for_run(self, run_id: str) -> Optional[str]:
        return self._intents_by_run.get(run_id)

    def is_run_completed(self, run_id: str) -> bool:
        return run_id in self._completed_runs

    def intent_for_hash(self, intent_manifest_hash: str) -> Optional[SyncIntentRecord]:
        return self._intents_by_hash.get(intent_manifest_hash)

    def record_intent(
        self,
        *,
        run_id: str,
        source_node: str,
        target_node: str,
        data_class: DataClass,
        artifact_path: str,
        artifact_sha256: str,
        source_revision: str,
        build_id: str,
        transport: TransportKind,
        operation: SyncOperation,
        timestamp_utc: str,
        expected_result: str,
        source_dirty: bool = False,
        dirty_state_digest: Optional[str] = None,
        explicit_export_approved: bool = False,
    ) -> Tuple[SyncIntentRecord, str]:
        """Validates all invariants and appends an intent manifest record to the chain."""
        validate_run_id(run_id)
        if run_id in self._intents_by_run:
            raise SyncConflictError(
                f"Duplicate run_id {run_id!r} in SyncLedger; manifests are immutable.",
                code="DUPLICATE_RUN_ID",
            )

        clean_path = validate_sync_path(artifact_path)
        validate_utc_timestamp(timestamp_utc)
        require_chronological(self._last_timestamp, timestamp_utc)
        data_class = require_enum(DataClass, data_class, "data_class")
        transport = require_enum(TransportKind, transport, "transport")
        operation = require_enum(SyncOperation, operation, "operation")

        clean_path = validate_intent_semantics(
            source_node=source_node,
            target_node=target_node,
            data_class=data_class,
            artifact_path=clean_path,
            artifact_sha256=artifact_sha256,
            source_revision=source_revision,
            build_id=build_id,
            transport=transport,
            operation=operation,
            expected_result=expected_result,
            source_dirty=source_dirty,
            dirty_state_digest=dirty_state_digest,
            explicit_export_approved=explicit_export_approved,
        )

        record = SyncIntentRecord(
            run_id=run_id,
            seq=len(self._lines) + 1,
            prev_hash=self._latest_hash,
            source_node=source_node,
            target_node=target_node,
            data_class=data_class,
            artifact_path=clean_path,
            artifact_sha256=artifact_sha256,
            source_revision=source_revision,
            source_dirty=source_dirty,
            dirty_state_digest=dirty_state_digest,
            build_id=build_id,
            transport=transport,
            operation=operation,
            timestamp_utc=timestamp_utc,
            expected_result=expected_result,
            explicit_export_approved=explicit_export_approved,
        )
        line = record.canonical_bytes().decode("utf-8")
        rec_hash = canonical_sha256(line)
        self._lines.append(line)
        self._latest_hash = rec_hash
        self._last_timestamp = timestamp_utc
        self._intents_by_hash[rec_hash] = record
        self._intents_by_run[run_id] = rec_hash
        return record, rec_hash

    def append_completion(
        self,
        *,
        run_id: str,
        intent_manifest_hash: str,
        transport: TransportKind,
        operation: SyncOperation,
        timestamp_utc: str,
        actual_result: str,
        exit_status: int,
        device_observation_hash: str,
        log_hash: str,
        receipt_hash: str,
        source_node: str = NODE_ALPHA,
        target_node: str = NODE_BETA,
    ) -> Tuple[SyncCompletionRecord, str]:
        """Appends execution evidence & receipt digests without mutating prior records."""
        validate_run_id(run_id)
        validate_sha256_digest(intent_manifest_hash, "intent_manifest_hash")
        validate_utc_timestamp(timestamp_utc)

        if intent_manifest_hash not in self._intents_by_hash:
            raise SyncConflictError(
                f"Unknown intent_manifest_hash {intent_manifest_hash} for run {run_id!r}.",
                code="UNBOUND_COMPLETION",
            )
        bound_intent = self._intents_by_hash[intent_manifest_hash]
        if bound_intent.run_id != run_id:
            raise SyncConflictError(
                f"Completion run_id {run_id!r} does not match bound intent run_id {bound_intent.run_id!r}.",
                code="RUN_ID_BINDING_MISMATCH",
            )
        if run_id in self._completed_runs:
            raise SyncConflictError(
                f"Completion for run_id {run_id!r} is already recorded; evidence records cannot be overwritten.",
                code="EVIDENCE_OVERWRITE_FORBIDDEN",
            )
        require_chronological(self._last_timestamp, timestamp_utc)
        transport = require_enum(TransportKind, transport, "transport")
        operation = require_enum(SyncOperation, operation, "operation")
        validate_completion_semantics(
            intent_operation=bound_intent.operation,
            source_node=source_node,
            target_node=target_node,
            transport=transport,
            operation=operation,
            actual_result=actual_result,
            exit_status=exit_status,
            intent_manifest_hash=intent_manifest_hash,
            device_observation_hash=device_observation_hash,
            log_hash=log_hash,
            receipt_hash=receipt_hash,
        )

        record = SyncCompletionRecord(
            run_id=run_id,
            seq=len(self._lines) + 1,
            prev_hash=self._latest_hash,
            intent_manifest_hash=intent_manifest_hash,
            source_node=source_node,
            target_node=target_node,
            transport=transport,
            operation=operation,
            timestamp_utc=timestamp_utc,
            actual_result=actual_result,
            exit_status=exit_status,
            device_observation_hash=device_observation_hash,
            log_hash=log_hash,
            receipt_hash=receipt_hash,
        )
        line = record.canonical_bytes().decode("utf-8")
        rec_hash = canonical_sha256(line)
        self._lines.append(line)
        self._latest_hash = rec_hash
        self._last_timestamp = timestamp_utc
        self._completed_runs[run_id] = rec_hash
        return record, rec_hash


def verify_sync_ledger(lines: Iterable[str]) -> str:
    """Re-validates a complete osiris.sync.v1 JSONL hash chain and returns its tail digest.

    Uses the same strict semantic validators as record creation (WP-02): exact field sets,
    no bool/int coercion, exact enums, chronological timestamps, authority rules, and the
    permitted intent -> completion operation transitions.
    """
    expected_prev = GENESIS_DIGEST
    expected_seq = 1
    last_ts: Optional[str] = None
    seen_intents: Dict[str, Tuple[str, SyncOperation]] = {}
    seen_runs: Dict[str, str] = {}
    completed_runs: set[str] = set()

    for raw_line in lines:
        stripped = raw_line.rstrip("\n")
        if "\r" in stripped:
            raise SyncContractError("CRLF line endings are forbidden in osiris.sync.v1 JSONL.", code="CRLF_FORBIDDEN")
        try:
            parsed = strict_parse_json(stripped)
        except SchemaValidationError as exc:
            raise SyncContractError(f"Invalid canonical JSON at seq {expected_seq}: {exc}", code="NON_CANONICAL_JSON") from exc

        if not isinstance(parsed, Mapping):
            raise SyncContractError("Ledger line must be a JSON object.", code="INVALID_RECORD_TYPE")

        schema = parsed.get("schema")
        if not isinstance(schema, str):
            raise SyncSchemaMismatchError(f"Schema field must be a string at seq {expected_seq}.", code="SCHEMA_MISMATCH")
        validate_schema_version(schema)

        recanonical = canonicalize_json(parsed).decode("utf-8")
        if recanonical != stripped:
            raise SyncContractError(
                f"Line at seq {expected_seq} is not in OSIRIS-CANONICAL-JSON-V1 (RFC 8785) form.",
                code="NON_CANONICAL_JSON",
            )

        rec_type = parsed.get("record_type")
        if rec_type == "intent":
            require_exact_fields(parsed, INTENT_RECORD_FIELDS, "intent")
        elif rec_type == "completion":
            require_exact_fields(parsed, COMPLETION_RECORD_FIELDS, "completion")
        else:
            raise SyncContractError(f"Unknown record_type {rec_type!r}.", code="UNKNOWN_RECORD_TYPE")

        seq = parsed.get("seq")
        if type(seq) is not int or seq != expected_seq:
            raise SyncContractError(
                f"Ledger sequence gap/mismatch: expected seq={expected_seq}, got {seq!r}.",
                code="SEQ_MISMATCH",
            )
        if parsed.get("prev_hash") != expected_prev:
            raise SyncContractError(
                f"Hash chain broken at seq {expected_seq}: expected prev_hash={expected_prev}, got {parsed.get('prev_hash')!r}.",
                code="HASH_CHAIN_BROKEN",
            )

        ts = parsed.get("timestamp_utc")
        if not isinstance(ts, str):
            raise SyncContractError(f"timestamp_utc must be a string at seq {expected_seq}.", code="INVALID_UTC_TIMESTAMP")
        validate_utc_timestamp(ts)
        require_chronological(last_ts, ts)

        run_id = parsed.get("run_id")
        if not isinstance(run_id, str):
            raise SyncSecurityViolationError(f"run_id must be a string at seq {expected_seq}.", code="UNSAFE_RUN_ID")
        validate_run_id(run_id)
        line_digest = canonical_sha256(stripped)

        if rec_type == "intent":
            if run_id in seen_runs:
                raise SyncConflictError(f"Duplicate intent run_id {run_id!r}.", code="DUPLICATE_RUN_ID")
            operation = require_enum(SyncOperation, parsed["operation"], "operation")
            validate_intent_semantics(
                source_node=parsed["source_node"],
                target_node=parsed["target_node"],
                data_class=require_enum(DataClass, parsed["data_class"], "data_class"),
                artifact_path=parsed["artifact_path"],
                artifact_sha256=parsed["artifact_sha256"],
                source_revision=parsed["source_revision"],
                build_id=parsed["build_id"],
                transport=require_enum(TransportKind, parsed["transport"], "transport"),
                operation=operation,
                expected_result=parsed["expected_result"],
                source_dirty=parsed["source_dirty"],
                dirty_state_digest=parsed["dirty_state_digest"],
                explicit_export_approved=parsed["explicit_export_approved"],
            )
            seen_intents[line_digest] = (run_id, operation)
            seen_runs[run_id] = line_digest
        else:
            intent_hash = parsed["intent_manifest_hash"]
            bound = seen_intents.get(intent_hash) if isinstance(intent_hash, str) else None
            if bound is None or bound[0] != run_id:
                raise SyncConflictError(
                    f"Completion at seq {expected_seq} references unbound intent {intent_hash!r}.",
                    code="UNBOUND_COMPLETION",
                )
            if run_id in completed_runs:
                raise SyncConflictError(
                    f"Duplicate completion for run_id {run_id!r} at seq {expected_seq}.",
                    code="EVIDENCE_OVERWRITE_FORBIDDEN",
                )
            validate_completion_semantics(
                intent_operation=bound[1],
                source_node=parsed["source_node"],
                target_node=parsed["target_node"],
                transport=require_enum(TransportKind, parsed["transport"], "transport"),
                operation=require_enum(SyncOperation, parsed["operation"], "operation"),
                actual_result=parsed["actual_result"],
                exit_status=parsed["exit_status"],
                intent_manifest_hash=intent_hash,
                device_observation_hash=parsed["device_observation_hash"],
                log_hash=parsed["log_hash"],
                receipt_hash=parsed["receipt_hash"],
            )
            completed_runs.add(run_id)

        expected_prev = line_digest
        expected_seq += 1
        last_ts = ts

    return expected_prev


# ---------------------------------------------------------------------------
# Section 3: Transactional Beta -> Alpha Deployment State Machine
# ---------------------------------------------------------------------------

class DeploymentTransaction:
    """Enforces the 11-step Beta -> Alpha deployment transaction (Section 3).

    Invariants:
    - Stages execute strictly in TRANSACTION_STAGE_ORDER.
    - A transport failure during DEPLOY or COLLECT_EVIDENCE may failover USB -> Wireless TLS.
    - A verification failure at VERIFY_INSTALLED_ARTIFACT aborts permanently and forbids
      falling back to any alternate build_id or artifact_sha256.
    """

    def __init__(
        self,
        *,
        run_id: str,
        data_class: DataClass,
        artifact_path: str,
        source_revision: str,
        expected_result: str,
        source_dirty: bool = False,
        dirty_state_digest: Optional[str] = None,
    ) -> None:
        self.run_id = validate_run_id(run_id)
        self.data_class = data_class
        self.artifact_path = validate_sync_path(artifact_path)
        self.source_revision = source_revision
        self.expected_result = expected_result
        self.source_dirty = source_dirty
        self.dirty_state_digest = dirty_state_digest

        self._completed_stages: List[TransactionStage] = []
        self._aborted_reason: Optional[str] = None
        self.build_id: Optional[str] = None
        self.artifact_sha256: Optional[str] = None
        self.intent_manifest_hash: Optional[str] = None
        self.completion_record_hash: Optional[str] = None
        self.resolution: Optional[NodeTransportResolution] = None
        self.exit_status: Optional[int] = None
        self.actual_result: Optional[str] = None
        self.device_observation_hash: Optional[str] = None
        self.log_hash: Optional[str] = None
        self.receipt_hash: Optional[str] = None

    @property
    def completed_stages(self) -> Tuple[TransactionStage, ...]:
        return tuple(self._completed_stages)

    @property
    def aborted(self) -> bool:
        return self._aborted_reason is not None

    def _require_next_stage(self, stage: TransactionStage) -> None:
        if self._aborted_reason is not None:
            raise SyncTransactionError(
                f"Transaction {self.run_id!r} is permanently aborted ({self._aborted_reason}); no fallback build or retry permitted.",
                code="TRANSACTION_ABORTED_NO_FALLBACK",
            )
        expected_idx = len(self._completed_stages)
        if expected_idx >= len(TRANSACTION_STAGE_ORDER) or TRANSACTION_STAGE_ORDER[expected_idx] != stage:
            expected_name = (
                TRANSACTION_STAGE_ORDER[expected_idx].value
                if expected_idx < len(TRANSACTION_STAGE_ORDER)
                else "COMPLETE"
            )
            raise SyncTransactionError(
                f"Invalid transaction stage {stage.value!r}; expected {expected_name!r}.",
                code="STAGE_ORDER_VIOLATION",
            )

    def mark_build(self, build_id: str) -> None:
        self._require_next_stage(TransactionStage.BUILD)
        if not isinstance(build_id, str) or not build_id.strip():
            raise SyncTransactionError("build_id must be non-empty.", code="INVALID_BUILD_ID")
        self.build_id = build_id
        self._completed_stages.append(TransactionStage.BUILD)

    def mark_test_passed(self) -> None:
        self._require_next_stage(TransactionStage.TEST)
        self._completed_stages.append(TransactionStage.TEST)

    def mark_artifact_hashed(self, artifact_sha256: str) -> None:
        self._require_next_stage(TransactionStage.HASH_ARTIFACT)
        validate_sha256_digest(artifact_sha256, "artifact_sha256")
        self.artifact_sha256 = artifact_sha256
        self._completed_stages.append(TransactionStage.HASH_ARTIFACT)

    def record_manifest(self, ledger: SyncLedger, *, transport_hint: TransportKind, timestamp_utc: str) -> str:
        self._require_next_stage(TransactionStage.RECORD_MANIFEST)
        assert self.build_id is not None and self.artifact_sha256 is not None
        _, digest = ledger.record_intent(
            run_id=self.run_id,
            source_node=NODE_BETA,
            target_node=NODE_ALPHA,
            data_class=self.data_class,
            artifact_path=self.artifact_path,
            artifact_sha256=self.artifact_sha256,
            source_revision=self.source_revision,
            build_id=self.build_id,
            transport=transport_hint,
            operation=SyncOperation.DEPLOY,
            timestamp_utc=timestamp_utc,
            expected_result=self.expected_result,
            source_dirty=self.source_dirty,
            dirty_state_digest=self.dirty_state_digest,
        )
        self.intent_manifest_hash = digest
        self._completed_stages.append(TransactionStage.RECORD_MANIFEST)
        return digest

    def select_alpha_transport(self, resolution: NodeTransportResolution) -> TransportKind:
        self._require_next_stage(TransactionStage.SELECT_ALPHA_TRANSPORT)
        if resolution.canonical_node != NODE_ALPHA:
            raise SyncIdentityMismatchError(
                f"Expected canonical_node='node_alpha', got {resolution.canonical_node!r}.",
                code="DEVICE_IDENTITY_MISMATCH",
            )
        self.resolution = resolution
        self._completed_stages.append(TransactionStage.SELECT_ALPHA_TRANSPORT)
        return resolution.selected_transport

    def failover_transport(self) -> TransportKind:
        """Switches USB -> Wireless TLS on transport drop without changing build/artifact identity."""
        if self._aborted_reason is not None:
            raise SyncTransactionError(
                f"Transaction {self.run_id!r} is aborted ({self._aborted_reason}); transport failover forbidden.",
                code="TRANSACTION_ABORTED_NO_FALLBACK",
            )
        if self.resolution is None:
            raise SyncTransactionError("Cannot failover before SELECT_ALPHA_TRANSPORT.", code="STAGE_ORDER_VIOLATION")
        self.resolution = switch_transport_on_failure(
            self.resolution,
            failed_endpoint=self.resolution.selected_endpoint,
        )
        return self.resolution.selected_transport

    def mark_deployed(self) -> None:
        self._require_next_stage(TransactionStage.DEPLOY)
        self._completed_stages.append(TransactionStage.DEPLOY)

    def verify_installed_artifact(self, installed_sha256: str) -> None:
        """Verifies installed digest on Alpha; aborts permanently without fallback on mismatch."""
        self._require_next_stage(TransactionStage.VERIFY_INSTALLED_ARTIFACT)
        validate_sha256_digest(installed_sha256, "installed_sha256")
        if installed_sha256 != self.artifact_sha256:
            self._aborted_reason = "VERIFICATION_FAILURE_NO_FALLBACK"
            raise SyncTransactionError(
                f"Installed artifact hash {installed_sha256} != expected {self.artifact_sha256}; aborting with zero fallback.",
                code="VERIFICATION_FAILURE_NO_FALLBACK",
                details={"expected": self.artifact_sha256, "installed": installed_sha256},
            )
        self._completed_stages.append(TransactionStage.VERIFY_INSTALLED_ARTIFACT)

    def mark_executed(self, *, exit_status: int, actual_result: str) -> None:
        self._require_next_stage(TransactionStage.RUN)
        if not isinstance(exit_status, int) or isinstance(exit_status, bool):
            raise SyncTransactionError("exit_status must be an integer.", code="INVALID_EXIT_STATUS")
        self.exit_status = exit_status
        self.actual_result = actual_result
        self._completed_stages.append(TransactionStage.RUN)

    def mark_evidence_collected(self) -> None:
        self._require_next_stage(TransactionStage.COLLECT_EVIDENCE)
        self._completed_stages.append(TransactionStage.COLLECT_EVIDENCE)

    def hash_results(
        self,
        *,
        device_observation_hash: str,
        log_hash: str,
        receipt_hash: str,
    ) -> None:
        self._require_next_stage(TransactionStage.HASH_RESULTS)
        validate_sha256_digest(device_observation_hash, "device_observation_hash")
        validate_sha256_digest(log_hash, "log_hash")
        validate_sha256_digest(receipt_hash, "receipt_hash")
        self.device_observation_hash = device_observation_hash
        self.log_hash = log_hash
        self.receipt_hash = receipt_hash
        self._completed_stages.append(TransactionStage.HASH_RESULTS)

    def return_to_beta(self, ledger: SyncLedger, *, timestamp_utc: str) -> str:
        self._require_next_stage(TransactionStage.RETURN_TO_BETA)
        assert (
            self.intent_manifest_hash is not None
            and self.resolution is not None
            and self.actual_result is not None
            and self.exit_status is not None
            and self.device_observation_hash is not None
            and self.log_hash is not None
            and self.receipt_hash is not None
        )
        _, comp_hash = ledger.append_completion(
            run_id=self.run_id,
            intent_manifest_hash=self.intent_manifest_hash,
            transport=self.resolution.selected_transport,
            operation=SyncOperation.COLLECT_EVIDENCE,
            timestamp_utc=timestamp_utc,
            actual_result=self.actual_result,
            exit_status=self.exit_status,
            device_observation_hash=self.device_observation_hash,
            log_hash=self.log_hash,
            receipt_hash=self.receipt_hash,
        )
        self.completion_record_hash = comp_hash
        self._completed_stages.append(TransactionStage.RETURN_TO_BETA)
        return comp_hash


# ---------------------------------------------------------------------------
# Section 8: Offline-First Alpha Execution, Local Receipt & Reconciliation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LocalAlphaReceipt:
    """Local receipt generated on Node Alpha during disconnected execution (Section 8)."""

    run_id: str
    intent_manifest_hash: str
    artifact_sha256: str
    exit_status: int
    actual_result: str
    device_observation_hash: str
    log_hash: str
    executed_at_utc: str

    def to_canonical_dict(self) -> Dict[str, Any]:
        return {
            "schema": LOCAL_RECEIPT_SCHEMA_V1,
            "producer_node": NODE_ALPHA,
            "run_id": self.run_id,
            "intent_manifest_hash": self.intent_manifest_hash,
            "artifact_sha256": self.artifact_sha256,
            "exit_status": self.exit_status,
            "actual_result": self.actual_result,
            "device_observation_hash": self.device_observation_hash,
            "log_hash": self.log_hash,
            "executed_at_utc": self.executed_at_utc,
        }

    def canonical_bytes(self) -> bytes:
        return canonicalize_json(self.to_canonical_dict())

    def receipt_hash(self) -> str:
        return canonical_sha256(self.canonical_bytes())


class AlphaOfflineQueue:
    """Local offline-first workload runner and evidence queue on Node Alpha (Section 8).

    Connectivity affects synchronization, not local execution capability.
    """

    def __init__(self, authorized_manifests: Mapping[str, SyncIntentRecord]) -> None:
        self._authorized: Dict[str, SyncIntentRecord] = dict(authorized_manifests)
        self._queued_receipts: List[LocalAlphaReceipt] = []

    @property
    def pending_count(self) -> int:
        return len(self._queued_receipts)

    def pending_receipts(self) -> Tuple[LocalAlphaReceipt, ...]:
        return tuple(self._queued_receipts)

    def record_offline_execution(
        self,
        *,
        intent_manifest_hash: str,
        installed_artifact_sha256: str,
        exit_status: int,
        actual_result: str,
        device_observation_hash: str,
        log_hash: str,
        executed_at_utc: str,
    ) -> LocalAlphaReceipt:
        """Executes an already-authorized workload offline and queues its local receipt."""
        validate_sha256_digest(intent_manifest_hash, "intent_manifest_hash")
        if intent_manifest_hash not in self._authorized:
            raise SyncSecurityViolationError(
                f"Node Alpha refuses offline execution for unauthorized manifest {intent_manifest_hash}.",
                code="UNAUTHORIZED_OFFLINE_WORKLOAD",
            )
        intent = self._authorized[intent_manifest_hash]
        validate_sha256_digest(installed_artifact_sha256, "installed_artifact_sha256")
        if installed_artifact_sha256 != intent.artifact_sha256:
            raise SyncTransactionError(
                f"Offline artifact digest {installed_artifact_sha256} != authorized {intent.artifact_sha256}.",
                code="VERIFICATION_FAILURE_NO_FALLBACK",
            )
        validate_sha256_digest(device_observation_hash, "device_observation_hash")
        validate_sha256_digest(log_hash, "log_hash")
        validate_utc_timestamp(executed_at_utc, "executed_at_utc")
        require_strict_int(exit_status, "exit_status", code="INVALID_EXIT_STATUS")
        require_nonempty_str(actual_result, "actual_result", code="MISSING_ACTUAL_RESULT")

        receipt = LocalAlphaReceipt(
            run_id=intent.run_id,
            intent_manifest_hash=intent_manifest_hash,
            artifact_sha256=installed_artifact_sha256,
            exit_status=exit_status,
            actual_result=actual_result,
            device_observation_hash=device_observation_hash,
            log_hash=log_hash,
            executed_at_utc=executed_at_utc,
        )
        self._queued_receipts.append(receipt)
        return receipt

    def reconcile_to_beta(
        self,
        ledger: SyncLedger,
        *,
        transport: TransportKind,
        reconciled_at_utc: str,
    ) -> Tuple[str, ...]:
        """Drains queued Alpha evidence into Beta's SyncLedger once connectivity returns."""
        validate_utc_timestamp(reconciled_at_utc, "reconciled_at_utc")
        appended_hashes: List[str] = []
        while self._queued_receipts:
            receipt = self._queued_receipts[0]
            # WP-02: validate manifest identity on Beta before accepting an offline receipt.
            bound_hash = ledger.intent_hash_for_run(receipt.run_id)
            if bound_hash is None or bound_hash != receipt.intent_manifest_hash:
                raise SyncConflictError(
                    f"Offline receipt for run {receipt.run_id!r} references manifest {receipt.intent_manifest_hash}, "
                    f"but Beta's ledger binds {bound_hash}.",
                    code="RECEIPT_MANIFEST_MISMATCH",
                )
            bound_intent = ledger.intent_for_hash(bound_hash)
            if bound_intent is None or bound_intent.artifact_sha256 != receipt.artifact_sha256:
                raise SyncTransactionError(
                    f"Offline receipt artifact {receipt.artifact_sha256} does not match the authorized manifest artifact.",
                    code="RECEIPT_ARTIFACT_MISMATCH",
                )
            _, comp_hash = ledger.append_completion(
                run_id=receipt.run_id,
                intent_manifest_hash=receipt.intent_manifest_hash,
                transport=transport,
                operation=SyncOperation.RECONCILE_OFFLINE,
                timestamp_utc=reconciled_at_utc,
                actual_result=receipt.actual_result,
                exit_status=receipt.exit_status,
                device_observation_hash=receipt.device_observation_hash,
                log_hash=receipt.log_hash,
                receipt_hash=receipt.receipt_hash(),
            )
            appended_hashes.append(comp_hash)
            self._queued_receipts.pop(0)
        return tuple(appended_hashes)
